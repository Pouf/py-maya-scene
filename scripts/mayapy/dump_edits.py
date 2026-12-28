# -*- coding: utf-8 -*-
"""Record what Maya does with edit commands on scenes (`<scene>.edits.json`).

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_edits.py samples/models/maya2025

A case opens a scene with its references not loaded, runs edit commands,
then asks query commands. A case that exports a file asks more of that file
once opened, under `exported`. One case per line, with every command, its
arguments, its flags by long name and what Maya returned or raised. The
`.mb` and `.ma` files of a scene share one file, a case the formats answer
differently is under `formats`. Runs under Python 2.7 (Maya 2018).
"""

from __future__ import print_function, unicode_literals

import io
import json
import os
import shutil
import sys
import tempfile

import maya.standalone

maya.standalone.initialize(name="python")
import maya.cmds as cmds  # noqa: E402

os.environ.setdefault("PY_MAYA_SAMPLES", "")
EXPORTS = os.path.realpath(tempfile.mkdtemp()).replace("\\", "/")
os.environ["PY_MAYA_EXPORTS"] = EXPORTS

MATRIX = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 4, 5, 6, 1]


def plug(*names):
    """The queries that tell the value and the flags of plugs."""
    calls = []
    for name in names:
        calls.append(("getAttr", [name], {}))
        for flag in ("lock", "keyable", "channelBox", "settable"):
            calls.append(("getAttr", [name], {flag: True}))
    return calls


def node(*names):
    """The queries that tell the lock of nodes and the flags of their attributes."""
    calls = []
    for name in names:
        calls.append(("lockNode", [name], {"query": True, "lock": True}))
        for flag in ("locked", "keyable", "channelBox"):
            calls.append(("listAttr", [name], {flag: True}))
    return calls


NAMES = [("ls", [], {}), ("ls", [], {"long": True}), ("ls", [], {"lockedNodes": True})]
INFO = [("fileInfo", [], {"query": True})]
T = "values.translate"
TX = "values.translateX"


def set_attr(name, *values, **flags):
    return ("setAttr", [name] + list(values), flags)


def connect(source, destination, **flags):
    return ("connectAttr", [source, destination], flags)


def disconnect(source, destination, **flags):
    return ("disconnectAttr", [source, destination], flags)


def wires(*names):
    """The queries that tell what plugs are connected to and what they hold."""
    calls = [("ls", [], {"type": "unitConversion"})]
    for name in names:
        calls.append(("listConnections", [name], {"connections": True, "plugs": True}))
        calls.append(("connectionInfo", [name], {"sourceFromDestination": True}))
        calls.append(("getAttr", [name], {}))
        calls.append(("getAttr", [name], {"settable": True}))
    return calls


def add(node, **flags):
    return ("addAttr", [node], flags)


def delete(*plugs, **flags):
    return ("deleteAttr", list(plugs), flags)


def create(node_type, **flags):
    return ("createNode", [node_type], flags)


def remove(*names, **flags):
    return ("delete", list(names), flags)


def parent(*names, **flags):
    return ("parent", list(names), flags)


def lock(name):
    return ("lockNode", [name], {"lock": True})


def tree(*names):
    """The queries that tell what nodes there are, how they are parented and
    what they are connected to."""
    calls = [
        ("ls", [], {}),
        ("ls", [], {"long": True}),
        ("ls", [], {"dagObjects": True, "long": True}),
    ]
    for name in names:
        calls.append(("objExists", [name], {}))
        calls.append(("nodeType", [name], {}))
        calls.append(("ls", [name], {"long": True}))
        calls.append(("listRelatives", [name], {"children": True, "fullPath": True}))
        calls.append(("listRelatives", [name], {"parent": True, "fullPath": True}))
        calls.append(("listConnections", [name], {"connections": True, "plugs": True}))
    return calls


def members(*names):
    return [("sets", [name], {"query": True}) for name in names]


def kinds(*types):
    return [("ls", [], {"type": node_type}) for node_type in types]


ASKED = [
    "exists",
    "attributeType",
    "longName",
    "shortName",
    "keyable",
    "channelBox",
    "hidden",
    "readable",
    "writable",
    "storable",
    "multi",
    "indexMatters",
    "usedAsColor",
    "usedAsFilename",
    "listParent",
    "listChildren",
    "listEnum",
    "listDefault",
    "minExists",
    "maxExists",
    "softMinExists",
    "softMaxExists",
    "minimum",
    "maximum",
    "softMin",
    "softMax",
]


def added(node, *names):
    """The queries that tell what attributes a node has and what they are."""
    calls = [("listAttr", [node], {"userDefined": True})]
    for name in names:
        for flag in ASKED:
            calls.append(("attributeQuery", [name], {"node": node, flag: True}))
        for flags in ({}, {"type": True}, {"keyable": True}, {"settable": True}):
            calls.append(("getAttr", [node + "." + name], flags))
        calls.append(("objExists", [node + "." + name], {}))
    return calls


# `addAttr -query` flags asked after an `addAttr -edit`
EDITED = [
    "niceName",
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
    "indexMatters",
    "disconnectBehaviour",
    "category",
]


def edited(*plugs):
    """The queries that tell what `addAttr -edit` changed on plugs."""
    calls = []
    for name in plugs:
        node, _, attribute = name.partition(".")
        for flag in EDITED:
            calls.append(("addAttr", [name], {"query": True, flag: True}))
        for flag in ("minimum", "maximum", "softMin", "softMax", "listEnum"):
            calls.append(("attributeQuery", [attribute], {"node": node, flag: True}))
        calls.append(("getAttr", [name], {}))
        calls.append(("getAttr", [name], {"keyable": True}))
        calls.append(("getAttr", [name], {"channelBox": True}))
    return calls


def edit(name, **flags):
    flags["edit"] = True
    return ("addAttr", [name], flags)


SELECTED = [
    ("ls", [], {"selection": True}),
    ("ls", [], {"selection": True, "long": True}),
]


def select(*names, **flags):
    return ("select", list(names), flags)


def sets(*names, **flags):
    return ("sets", list(names), flags)


def shading(node_type, **flags):
    return ("shadingNode", [node_type], flags)


def placed(*names):
    """The queries that tell where transforms are, in their parent and in
    the world."""
    calls = []
    for name in names:
        for flag in ("translation", "rotation", "scale"):
            calls.append(("xform", [name], {"query": True, flag: True}))
            calls.append(
                ("xform", [name], {"query": True, "worldSpace": True, flag: True})
            )
        calls.append(("xform", [name], {"query": True, "matrix": True}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "matrix": True})
        )
        for attribute in ("translate", "rotate", "scale", "worldMatrix[0]"):
            calls.append(("getAttr", [name + "." + attribute], {}))
    return calls


SG = sets(renderable=True, noSurfaceShader=True, empty=True, name="paintSG")
LIGHTS = [("listConnections", ["paintSG"], {"connections": True, "plugs": True})]
R = "shown.ranged"
S = "source1."


# Scene > cases, each a name, the edits and the queries asked after them
# What an instanced shape is connected to
LINKED = [
    ("listConnections", ["probeMult"], {"connections": True, "plugs": True}),
    ("connectionInfo", ["probeMult.i[0]"], {"sourceFromDestination": True}),
]
CASES = {
    "instances": [
        (
            "create under a node holding an instance",
            [create("transform", name="extra", parent="heroInstance")],
            [
                (
                    "listRelatives",
                    ["heroInstance"],
                    {"children": True, "fullPath": True},
                ),
                ("ls", [], {"dagObjects": True, "long": True}),
            ],
        ),
        (
            "connect from a second instance",
            [
                create("multMatrix", name="probeMult"),
                connect(
                    "|copies|heroInstance|heroShape.worldMatrix[1]", "probeMult.i[0]"
                ),
            ],
            LINKED,
        ),
        (
            "connect from a first instance",
            [
                create("multMatrix", name="probeMult"),
                connect("|hero|heroShape.worldMatrix[0]", "probeMult.i[0]"),
            ],
            LINKED,
        ),
    ],
    "transforms": [
        ("move a child", [("move", [1, 2, 3, "kid"], {})], placed("kid", "box")),
        (
            "move a pivoted node",
            [("move", [1, 2, 3, "pivoted"], {})],
            placed("pivoted"),
        ),
        (
            "move a pivoted node relative",
            [("move", [1, 2, 3, "pivoted"], {"relative": True})],
            placed("pivoted"),
        ),
        (
            "rotate a pivoted node",
            [("rotate", [0.1, 0.2, 0.3, "pivoted"], {})],
            placed("pivoted"),
        ),
        (
            "scale a pivoted node",
            [("scale", [2, 1, 1, "pivoted"], {})],
            placed("pivoted"),
        ),
        ("move a loose node", [("move", [1, 2, 3, "loose"], {})], placed("loose")),
        ("move an offset node", [("move", [1, 2, 3, "offset"], {})], placed("offset")),
        (
            "xform world translation of a joint",
            [("xform", ["elbow"], {"worldSpace": True, "translation": [1, 2, 3]})],
            placed("elbow", "tip"),
        ),
        (
            "xform world rotation of a joint",
            [("xform", ["elbow"], {"worldSpace": True, "rotation": [0.1, 0.2, 0.3]})],
            placed("elbow"),
        ),
        (
            "rotate a joint relative",
            [("rotate", [0.1, 0, 0, "elbow"], {"relative": True})],
            placed("elbow"),
        ),
        (
            "xform matrix of an offset node",
            [("xform", ["offset"], {"matrix": MATRIX})],
            placed("offset"),
        ),
        (
            "parent keeping the place under a sheared group",
            [parent("order1", "kid")],
            placed("order1"),
        ),
        ("parent a joint keeping the place", [parent("tip", "kid")], placed("tip")),
        (
            "parent to the world keeping the place",
            [parent("kid", world=True)],
            placed("kid"),
        ),
    ],
    "units": [
        ("number", [set_attr(TX, 2)], plug(TX, T)),
        ("short name", [set_attr("values.tx", 2)], plug(TX)),
        ("same number", [set_attr(TX, 1)], plug(TX)),
        ("angle", [set_attr("values.rotateX", 45)], plug("values.rotateX")),
        ("bool", [set_attr("values.visibility", False)], plug("values.visibility")),
        ("bool from 5", [set_attr("values.visibility", 5)], plug("values.visibility")),
        ("enum", [set_attr("values.rotateOrder", 3)], plug("values.rotateOrder")),
        (
            "enum beyond",
            [set_attr("values.rotateOrder", 9)],
            plug("values.rotateOrder"),
        ),
        (
            "enum decimal",
            [set_attr("values.rotateOrder", 2.7)],
            plug("values.rotateOrder"),
        ),
        (
            "long decimal",
            [set_attr("added.cellsX", 2.7), set_attr("added.cellsY", -2.7)],
            plug("added.cells"),
        ),
        ("long half", [set_attr("added.cellsX", 2.5)], plug("added.cellsX")),
        ("added linear", [set_attr("added.distance", 0.25)], plug("added.distance")),
        ("added angle", [set_attr("added.angle", 90)], plug("added.angle")),
        ("text for a number", [set_attr(TX, "a")], plug(TX)),
        ("no value", [set_attr(TX)], plug(TX)),
        ("two numbers", [set_attr(TX, 1, 2)], plug(TX)),
        ("compound", [set_attr(T, 4, 5, 6)], plug(T, TX)),
        ("compound typed", [set_attr(T, 4, 5, 6, type="double3")], plug(T)),
        ("compound other type", [set_attr(T, 4, 5, 6, type="float3")], plug(T)),
        ("compound short", [set_attr(T, 4, 5)], plug(T)),
        ("compound long", [set_attr(T, 4, 5, 6, 7)], plug(T)),
        ("compound list", [set_attr(T, [4, 5, 6])], plug(T)),
        ("compound list typed", [set_attr(T, [4, 5, 6], type="double3")], plug(T)),
        ("compound one", [set_attr(T, 4)], plug(T)),
        (
            "float3",
            [set_attr("color.overrideColorRGB", 0.1, 0.2, 0.3)],
            plug("color.overrideColorRGB"),
        ),
        ("long2", [set_attr("added.cells", 7, 8)], plug("added.cells")),
        (
            "long2 typed",
            [set_attr("added.cells", 7, 8, type="long2")],
            plug("added.cells"),
        ),
        ("long2 decimals", [set_attr("added.cells", 7.6, -8.6)], plug("added.cells")),
        (
            "added double3",
            [set_attr("added.position", 4, 5, 6)],
            plug("added.position"),
        ),
        (
            "child of added",
            [set_attr("added.positionY", 9)],
            plug("added.position", "added.positionY"),
        ),
        ("locked", [set_attr("locks.translateX", 9)], plug("locks.translateX")),
        (
            "locked parent",
            [set_attr("locks.translate", 7, 8, 9)],
            plug("locks.translate"),
        ),
        (
            "unlock",
            [set_attr("locks.translate", lock=False), set_attr("locks.translateX", 9)],
            plug("locks.translate", "locks.translateX") + node("locks"),
        ),
        (
            "unlock a child of a locked parent",
            [set_attr("locks.translateX", lock=False), set_attr("locks.translateX", 9)],
            plug("locks.translate", "locks.translateX") + node("locks"),
        ),
        (
            "lock",
            [set_attr(TX, lock=True), set_attr(TX, 5)],
            plug(TX, T) + node("values"),
        ),
        ("lock compound", [set_attr(T, lock=True)], plug(TX, T) + node("values")),
        ("value and lock", [set_attr(TX, 5, lock=True)], plug(TX)),
        (
            "unlock and value",
            [set_attr("locks.rotateX", 5, lock=False)],
            plug("locks.rotateX"),
        ),
        ("lock with 1", [set_attr(TX, lock=1)], plug(TX)),
        ("keyable off", [set_attr(TX, keyable=False)], plug(TX) + node("values")),
        ("channel box", [set_attr(TX, channelBox=True)], plug(TX) + node("values")),
        (
            "keyable off then channel box",
            [set_attr(TX, keyable=False), set_attr(TX, channelBox=True)],
            plug(TX) + node("values"),
        ),
        (
            "keyable and channel box",
            [set_attr(TX, keyable=True, channelBox=True)],
            plug(TX),
        ),
        (
            "keyable off and channel box",
            [set_attr(TX, keyable=False, channelBox=True)],
            plug(TX),
        ),
        (
            "keyable on",
            [set_attr("values.inheritsTransform", keyable=True)],
            plug("values.inheritsTransform") + node("values"),
        ),
        (
            "channel box off",
            [set_attr("locks.rotateZ", channelBox=False)],
            plug("locks.rotateZ") + node("locks"),
        ),
        (
            "keyable on from channel box",
            [set_attr("locks.rotateZ", keyable=True)],
            plug("locks.rotateZ") + node("locks"),
        ),
        (
            "keyable compound",
            [set_attr(T, keyable=False)],
            plug(T, TX) + node("values"),
        ),
        (
            "connected",
            [set_attr("sequence.colorManagementEnabled", False)],
            plug("sequence.colorManagementEnabled"),
        ),
        (
            "lock connected",
            [set_attr("sequence.colorManagementEnabled", lock=True)],
            plug("sequence.colorManagementEnabled"),
        ),
        ("animated", [set_attr("anim.translateX", 5)], plug("anim.translateX")),
        ("animated time", [set_attr("added.moment", 5)], plug("added.moment")),
        (
            "lock animated",
            [set_attr("anim.translateX", lock=True)],
            plug("anim.translateX"),
        ),
        (
            "element",
            [set_attr("added.sparse[5]", 7)],
            plug("added.sparse[5]", "added.sparse"),
        ),
        (
            "new element",
            [set_attr("added.sparse[9]", 7)],
            plug("added.sparse[9]", "added.sparse"),
        ),
        ("multi with no index", [set_attr("added.sparse", 7)], plug("added.sparse")),
        (
            "lock element",
            [set_attr("added.sparse[0]", lock=True)],
            plug("added.sparse[0]", "added.sparse[5]"),
        ),
        (
            "lock multi",
            [set_attr("added.sparse", lock=True)],
            plug("added.sparse[0]", "added.sparse"),
        ),
        (
            "string",
            [set_attr("sequence.fileTextureName", "P:/a/b.exr", type="string")],
            plug("sequence.fileTextureName"),
        ),
        (
            "string with no type",
            [set_attr("sequence.colorSpace", "Raw")],
            plug("sequence.colorSpace"),
        ),
        (
            "empty string",
            [set_attr("sequence.colorSpace", "", type="string")],
            plug("sequence.colorSpace"),
        ),
        (
            "string with an accent",
            [set_attr("sequence.fileTextureName", "caf\u00e9.exr", type="string")],
            plug("sequence.fileTextureName"),
        ),
        (
            "string with escapes",
            [set_attr("sequence.fileTextureName", 'a"b\\c\nd\te', type="string")],
            plug("sequence.fileTextureName"),
        ),
        ("string for a number", [set_attr(TX, "5", type="string")], plug(TX)),
        (
            "number for a string",
            [set_attr("sequence.colorSpace", 5)],
            plug("sequence.colorSpace"),
        ),
        (
            "number typed string",
            [set_attr("sequence.colorSpace", 5, type="string")],
            plug("sequence.colorSpace"),
        ),
        (
            "double array",
            [set_attr("added.doubles", [3.5, 4.5], type="doubleArray")],
            plug("added.doubles"),
        ),
        (
            "double array counted",
            [set_attr("added.doubles", 2, 3.5, 4.5, type="doubleArray")],
            plug("added.doubles"),
        ),
        (
            "int array",
            [set_attr("added.ints", [7, 8], type="Int32Array")],
            plug("added.ints"),
        ),
        (
            "matrix data",
            [set_attr("added.dataMatrix", MATRIX, type="matrix")],
            plug("added.dataMatrix"),
        ),
        (
            "matrix data loose",
            [set_attr("added.dataMatrix", *MATRIX, type="matrix")],
            plug("added.dataMatrix"),
        ),
        (
            "matrix attribute",
            [set_attr("added.attrMatrix", MATRIX, type="matrix")],
            plug("added.attrMatrix"),
        ),
        (
            "vector array",
            [set_attr("added.vectors", 2, (7, 8, 9), (1, 2, 3), type="vectorArray")],
            plug("added.vectors"),
        ),
        (
            "point array",
            [set_attr("added.points", 1, (7, 8, 9, 1), type="pointArray")],
            plug("added.points"),
        ),
        ("missing node", [set_attr("noSuchNode.translateX", 1)], []),
        ("missing attribute", [set_attr("values.noSuchAttribute", 1)], []),
        ("no attribute", [set_attr("values", 1)], []),
        (
            "default node",
            [set_attr("lambert1.color", 1, 0, 0, type="double3")],
            plug("lambert1.color"),
        ),
        (
            "default node number",
            [set_attr("lambert1.diffuse", 0.5)],
            plug("lambert1.diffuse"),
        ),
        ("startup camera", [set_attr("persp.translateX", 1)], plug("persp.translateX")),
        (
            "lock node",
            [("lockNode", ["values"], {})],
            node("values") + NAMES,
        ),
        (
            "locked node",
            [
                ("lockNode", ["values"], {"lock": True}),
                set_attr(TX, 5),
                set_attr("values.translateY", lock=True),
                set_attr("values.translateZ", keyable=False),
                ("rename", ["values", "other"], {}),
            ],
            plug(TX, "values.translateY", "values.translateZ") + node("values") + NAMES,
        ),
        (
            "lock then unlock",
            [
                ("lockNode", ["values"], {"lock": True}),
                ("lockNode", ["values"], {"lock": False}),
                ("rename", ["values", "other"], {}),
            ],
            NAMES,
        ),
        (
            "unlock an unlocked node",
            [("lockNode", ["values"], {"lock": False})],
            node("values"),
        ),
        ("lock two", [("lockNode", ["values", "locks"], {})], node("values", "locks")),
        (
            "lock a list",
            [("lockNode", [["values", "locks"]], {"lock": True})],
            node("values", "locks"),
        ),
        ("lock nothing", [("lockNode", [], {})], NAMES),
        ("lock a missing node", [("lockNode", ["noSuchNode"], {})], []),
        ("lock a default node", [("lockNode", ["lambert1"], {})], node("lambert1")),
        (
            "lock a shape",
            [("lockNode", ["rangeShape"], {})],
            node("rangeShape", "range"),
        ),
        ("lock name", [("lockNode", ["values"], {"lockName": True})], node("values")),
        (
            "ask the lock of two",
            [],
            [("lockNode", ["values", "locks"], {"query": True, "lock": True})],
        ),
        (
            "info",
            [("fileInfo", ["note", "hello"], {})],
            INFO + [("fileInfo", ["note"], {"query": True})],
        ),
        ("info again", [("fileInfo", ["application", "other"], {})], INFO),
        ("info removed", [("fileInfo", [], {"remove": "product"})], INFO),
        ("info missing removed", [("fileInfo", [], {"remove": "noSuchKey"})], INFO),
        (
            "info with escapes",
            [("fileInfo", ["note", 'a"b\\c\nd \u00e9'], {})],
            INFO + [("fileInfo", ["note"], {"query": True})],
        ),
        ("info with no value", [("fileInfo", ["note", ""], {})], INFO),
        ("info with no key", [("fileInfo", ["", "value"], {})], INFO),
        ("info with one word", [("fileInfo", ["note"], {})], INFO),
        ("info with a space", [("fileInfo", ["my note", "a b"], {})], INFO),
        (
            "info twice",
            [
                ("fileInfo", ["note", "one"], {}),
                ("fileInfo", ["other", "two"], {}),
                ("fileInfo", ["note", "three"], {}),
            ],
            INFO,
        ),
        ("ask a missing info", [], [("fileInfo", ["noSuchKey"], {"query": True})]),
        (
            "size of a multi",
            [set_attr("added.sparse", size=5)],
            [
                ("getAttr", ["added.sparse"], {"size": True}),
                ("getAttr", ["added.sparse"], {"multiIndices": True}),
                ("getAttr", ["added.sparse"], {}),
            ],
        ),
        (
            "size of an element",
            [set_attr("added.sparse[7]", 2, size=1)],
            [
                ("getAttr", ["added.sparse"], {"size": True}),
                ("getAttr", ["added.sparse"], {"multiIndices": True}),
                ("getAttr", ["added.sparse[7]"], {}),
            ],
        ),
        ("size of a number", [set_attr(TX, 2, size=3)], plug(TX)),
        ("edit flag", [set_attr(TX, edit=True, keyable=False)], plug(TX)),
        ("edit flag with a value", [set_attr(TX, 3, edit=True)], plug(TX)),
    ],
    "queries": [
        (
            "below the minimum",
            [set_attr("shown.ranged", 0.001)],
            plug("shown.ranged"),
        ),
        ("above the maximum", [set_attr("shown.ranged", 5)], plug("shown.ranged")),
        ("clamped", [set_attr("shown.ranged", 5, clamp=True)], plug("shown.ranged")),
        ("in range", [set_attr("shown.ranged", 0.01)], plug("shown.ranged")),
        ("angle beyond", [set_attr("shown.turn", 120)], plug("shown.turn")),
        ("enum gap", [set_attr("shown.choice", 3)], plug("shown.choice")),
        ("enum field", [set_attr("shown.choice", 6)], plug("shown.choice")),
        ("enum beyond", [set_attr("shown.choice", 9)], plug("shown.choice")),
        ("driven", [set_attr("shown.driven", 5)], plug("shown.driven")),
        ("not writable", [set_attr("shown.noWrite", 5)], plug("shown.noWrite")),
        ("message", [set_attr("shown.link", 1)], []),
        (
            "string array",
            [set_attr("kinds.heldStringArray", 2, "x", "y", type="stringArray")],
            plug("kinds.heldStringArray"),
        ),
        (
            "string array list",
            [set_attr("kinds.heldStringArray", ["x", "y"], type="stringArray")],
            plug("kinds.heldStringArray"),
        ),
        (
            "empty string array",
            [set_attr("kinds.heldStringArray", 0, type="stringArray")],
            plug("kinds.heldStringArray"),
        ),
        (
            "added string",
            [set_attr("kinds.emptyString", "new", type="string")],
            plug("kinds.emptyString"),
        ),
        (
            "child of a compound",
            [set_attr("compounds.pairB", 7), set_attr("compounds.togglesB", True)],
            plug("compounds.pair", "compounds.toggles"),
        ),
        (
            "mixed compound",
            [set_attr("compounds.pair", 2.5, 3)],
            plug("compounds.pair"),
        ),
        (
            "element of a compound multi",
            [
                set_attr("compounds.pairs[0]", 5, 6),
                set_attr("compounds.pairs[7].pairsA", 9),
            ],
            plug("compounds.pairs[0]", "compounds.pairs[7]"),
        ),
        ("float3 color", [set_attr("shown.tint", 0.1, 0.2, 0.3)], plug("shown.tint")),
        ("keyed", [set_attr("timed.translateX", 9)], plug("timed.translateX")),
        (
            "connect",
            [connect(S + "translateY", "direct.translateY")],
            wires("direct.translateY", S + "translateY"),
        ),
        (
            "connect by short names",
            [connect(S + "ty", "direct.tz")],
            wires("direct.tz"),
        ),
        (
            "connect a compound",
            [connect(S + "rotate", "whole.rotate")],
            wires("whole.rotate", "whole.rotateX"),
        ),
        (
            "connect a child of a connected parent",
            [connect(S + "translateX", "whole.translateX")],
            wires("whole.translateX", "whole.translate"),
        ),
        (
            "connect the parent of a connected child",
            [connect(S + "translate", "direct.translate")],
            wires("direct.translate", "direct.translateX"),
        ),
        (
            "connect a connected plug",
            [connect(S + "translateY", "direct.translateX")],
            wires("direct.translateX"),
        ),
        (
            "connect a connected plug by force",
            [connect(S + "translateY", "direct.translateX", force=True)],
            wires("direct.translateX", S + "translateX"),
        ),
        (
            "connect twice",
            [connect(S + "translateX", "direct.translateX")],
            wires("direct.translateX"),
        ),
        (
            "connect twice by force",
            [connect(S + "translateX", "direct.translateX", force=True)],
            wires("direct.translateX"),
        ),
        (
            "connect to itself",
            [connect("direct.translateY", "direct.translateY")],
            wires("direct.translateY"),
        ),
        (
            "connect in a loop",
            [connect("direct.translateX", S + "translateX")],
            wires(S + "translateX"),
        ),
        (
            "connect a locked plug",
            [
                set_attr("direct.translateY", lock=True),
                connect(S + "translateY", "direct.translateY"),
            ],
            wires("direct.translateY"),
        ),
        (
            "connect and lock",
            [connect(S + "translateY", "direct.translateY", lock=True)],
            wires("direct.translateY") + plug("direct.translateY"),
        ),
        (
            "connect an angle to a length",
            [connect(S + "rotateX", "direct.translateY")],
            wires("direct.translateY"),
        ),
        (
            "connect a length to a number",
            [connect(S + "translateX", "mixed.scaleX")],
            wires("mixed.scaleX"),
        ),
        (
            "connect an angle to a number",
            [connect(S + "rotateX", "mixed.scaleY")],
            wires("mixed.scaleY"),
        ),
        (
            "connect a number to a number",
            [connect(S + "scaleX", "mixed.scaleZ")],
            wires("mixed.scaleZ"),
        ),
        (
            "connect a bool to a number",
            [connect(S + "visibility", "mixed.scaleZ")],
            wires("mixed.scaleZ"),
        ),
        (
            "connect a number to an enum",
            [connect(S + "scaleX", "mixed.rotateOrder")],
            wires("mixed.rotateOrder"),
        ),
        (
            "connect an enum to a bool",
            [connect(S + "rotateOrder", "mixed.visibility")],
            wires("mixed.visibility"),
        ),
        (
            "connect a number to a compound",
            [connect(S + "scaleX", "mixed.scale")],
            wires("mixed.scale"),
        ),
        (
            "connect a compound to a number",
            [connect(S + "translate", "mixed.scaleX")],
            wires("mixed.scaleX"),
        ),
        (
            "connect lengths to numbers",
            [connect(S + "translate", "mixed.scale")],
            wires("mixed.scale"),
        ),
        (
            "connect doubles to floats",
            [connect(S + "scale", "shown.tint")],
            wires("shown.tint"),
        ),
        (
            "connect a message",
            [connect(S + "message", "compounds.links[3]")],
            wires("compounds.links[3]"),
        ),
        (
            "connect a message to a number",
            [connect(S + "message", "mixed.scaleX")],
            wires("mixed.scaleX"),
        ),
        (
            "connect a string",
            [connect("kinds.heldString", "kinds.emptyString")],
            wires("kinds.emptyString"),
        ),
        (
            "connect a string to a number",
            [connect("kinds.heldString", "mixed.scaleX")],
            wires("mixed.scaleX"),
        ),
        (
            "connect an array",
            [connect("kinds.heldDoubleArray", "kinds.emptyDoubleArray")],
            wires("kinds.emptyDoubleArray"),
        ),
        (
            "connect to a multi",
            [connect(S + "scaleX", "compounds.numbers")],
            wires("compounds.numbers"),
        ),
        (
            "connect to the next element",
            [connect(S + "scaleX", "compounds.numbers", nextAvailable=True)],
            wires("compounds.numbers"),
        ),
        (
            "connect to the next element twice",
            [
                connect(S + "scaleX", "compounds.noNumbers", nextAvailable=True),
                connect(S + "scaleY", "compounds.noNumbers", nextAvailable=True),
            ],
            wires("compounds.noNumbers"),
        ),
        (
            "connect to an element",
            [connect(S + "scaleX", "compounds.numbers[7]")],
            wires("compounds.numbers[7]", "compounds.numbers"),
        ),
        (
            "connect from an element",
            [connect("compounds.numbers[0]", "mixed.scaleX")],
            wires("mixed.scaleX"),
        ),
        (
            "connect to a plug of any data",
            [connect(S + "translateX", "picked.input[40]")],
            wires("picked.input[40]"),
        ),
        (
            "connect to a set",
            [
                connect(
                    "block.instObjGroups[0]",
                    "vertexSet.dagSetMembers",
                    nextAvailable=True,
                )
            ],
            wires("vertexSet.dagSetMembers")
            + [("sets", ["vertexSet"], {"query": True})],
        ),
        (
            "connect a missing node",
            [connect("noSuchNode.translateX", "mixed.scaleX")],
            [],
        ),
        (
            "connect a missing attribute",
            [connect(S + "noSuchAttribute", "mixed.scaleX")],
            [],
        ),
        (
            "connect to a missing node",
            [connect(S + "translateX", "noSuchNode.scaleX")],
            [],
        ),
        ("connect nodes", [connect("source1", "mixed")], []),
        (
            "connect to an output",
            [connect(S + "translateX", "mixed.boundingBoxMinX")],
            wires("mixed.boundingBoxMinX"),
        ),
        (
            "connect what is not readable",
            [connect("shown.noRead", "mixed.scaleX")],
            wires("mixed.scaleX"),
        ),
        (
            "connect to what is not writable",
            [connect(S + "scaleX", "shown.noWrite")],
            wires("shown.noWrite"),
        ),
        (
            "connect an animated plug",
            [connect(S + "translateY", "timed.translateX")],
            wires("timed.translateX"),
        ),
        (
            "connect an animated plug by force",
            [connect(S + "translateY", "timed.translateX", force=True)],
            wires("timed.translateX") + [("ls", [], {"type": "animCurve"})],
        ),
        (
            "connect to a default node",
            [connect(S + "scaleX", "lambert1.diffuse")],
            wires("lambert1.diffuse"),
        ),
        (
            "connect the time",
            [connect("time1.outTime", "mixed.scaleX")],
            wires("mixed.scaleX"),
        ),
        (
            "connect a matrix",
            [connect(S + "matrix", "shown.atMatrix")],
            wires("shown.atMatrix"),
        ),
        (
            "connect an output",
            [connect(S + "boundingBoxMinX", "mixed.scaleX")],
            wires("mixed.scaleX"),
        ),
        (
            "disconnect",
            [disconnect(S + "translateX", "direct.translateX")],
            wires("direct.translateX", "chained.translateZ"),
        ),
        (
            "disconnect a compound",
            [disconnect(S + "translate", "whole.translate")],
            wires("whole.translate"),
        ),
        (
            "disconnect what is not connected",
            [disconnect(S + "translateY", "direct.translateY")],
            wires("direct.translateY"),
        ),
        (
            "disconnect the other way",
            [disconnect("direct.translateX", S + "translateX")],
            wires("direct.translateX"),
        ),
        (
            "disconnect a child of a connected parent",
            [disconnect(S + "translateX", "whole.translateX")],
            wires("whole.translateX", "whole.translate"),
        ),
        (
            "disconnect through a conversion",
            [disconnect(S + "translateX", "crossed.scaleY")],
            wires("crossed.scaleY"),
        ),
        (
            "disconnect a conversion",
            [disconnect("unitConversion1.output", "crossed.scaleY")],
            wires("crossed.scaleY", "unitConversion1.input"),
        ),
        (
            "disconnect a message",
            [disconnect(S + "message", "shown.link")],
            wires("shown.link"),
        ),
        (
            "disconnect a locked plug",
            [
                set_attr("direct.translateX", lock=True),
                disconnect(S + "translateX", "direct.translateX"),
            ],
            wires("direct.translateX"),
        ),
        (
            "disconnect a curve",
            [disconnect("timed_translateX.output", "timed.translateX")],
            wires("timed.translateX") + [("ls", [], {"type": "animCurve"})],
        ),
        (
            "disconnect a member of a set",
            [
                disconnect(
                    "blockShape.instObjGroups[0].objectGroups[1]",
                    "vertexSet.dagSetMembers[0]",
                )
            ],
            wires("vertexSet.dagSetMembers")
            + [("sets", ["vertexSet"], {"query": True})],
        ),
        (
            "disconnect the next element",
            [
                disconnect(
                    "blockShape.instObjGroups[0].objectGroups[1]",
                    "vertexSet.dagSetMembers",
                    nextAvailable=True,
                )
            ],
            wires("vertexSet.dagSetMembers"),
        ),
        (
            "disconnect an element",
            [disconnect(S + "scaleX", "compounds.followers[1]")],
            wires("compounds.followers[1]", "compounds.followers"),
        ),
        (
            "disconnect a plug of any data",
            [disconnect(S + "translate", "picked.input[1]")],
            wires("picked.input[1]"),
        ),
        (
            "disconnect then connect",
            [
                disconnect(S + "translateX", "direct.translateX"),
                connect(S + "translateZ", "direct.translateX"),
            ],
            wires("direct.translateX"),
        ),
        (
            "disconnect a missing node",
            [disconnect("noSuchNode.translateX", "direct.translateX")],
            [],
        ),
        ("add", [add("mixed", longName="extra")], added("mixed", "extra")),
        (
            "add a long",
            [add("mixed", longName="extra", attributeType="long", defaultValue=3)],
            added("mixed", "extra"),
        ),
        (
            "add with a short name",
            [
                add(
                    "mixed",
                    longName="extraLong",
                    shortName="exl",
                    attributeType="double",
                )
            ],
            added("mixed", "extraLong", "exl"),
        ),
        ("add by a short name", [add("mixed", shortName="exs")], added("mixed", "exs")),
        (
            "add a keyable bool",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="bool",
                    keyable=True,
                    defaultValue=True,
                )
            ],
            added("mixed", "extra") + node("mixed"),
        ),
        (
            "add an enum",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="enum",
                    enumName="a:b:c=5",
                    defaultValue=1,
                )
            ],
            added("mixed", "extra"),
        ),
        (
            "add an enum with no names",
            [add("mixed", longName="extra", attributeType="enum")],
            added("mixed", "extra"),
        ),
        (
            "add limits the wrong way round",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="double",
                    minValue=5,
                    maxValue=2,
                    softMinValue=4,
                    softMaxValue=3,
                )
            ],
            added("mixed", "extra"),
        ),
        (
            "add a float with limits",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="float",
                    minValue=0,
                    maxValue=1,
                    softMinValue=0.2,
                    softMaxValue=0.8,
                    defaultValue=0.5,
                )
            ],
            added("mixed", "extra"),
        ),
        (
            "add a length",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="doubleLinear",
                    defaultValue=3,
                    minValue=1,
                )
            ],
            added("mixed", "extra"),
        ),
        (
            "add an angle",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="doubleAngle",
                    defaultValue=1,
                )
            ],
            added("mixed", "extra"),
        ),
        (
            "add a time",
            [add("mixed", longName="extra", attributeType="time", defaultValue=2)],
            added("mixed", "extra"),
        ),
        (
            "add small numbers",
            [
                add(
                    "mixed",
                    longName="extraShort",
                    attributeType="short",
                    defaultValue=2,
                ),
                add("mixed", longName="extraByte", attributeType="byte"),
                add("mixed", longName="extraChar", attributeType="char"),
            ],
            added("mixed", "extraShort", "extraByte", "extraChar"),
        ),
        (
            "add a string",
            [
                add("mixed", longName="extra", dataType="string"),
                set_attr("mixed.extra", "text", type="string"),
            ],
            added("mixed", "extra"),
        ),
        (
            "add a file name",
            [add("mixed", longName="extra", dataType="string", usedAsFilename=True)],
            added("mixed", "extra"),
        ),
        (
            "add hidden and not stored",
            [
                add("mixed", longName="extraHidden", hidden=True),
                add("mixed", longName="extraLoose", storable=False),
                add("mixed", longName="extraOut", writable=False),
                add("mixed", longName="extraIn", readable=False),
            ],
            added("mixed", "extraHidden", "extraLoose", "extraOut", "extraIn"),
        ),
        (
            "add a message",
            [add("mixed", longName="extra", attributeType="message")],
            added("mixed", "extra"),
        ),
        (
            "add a multi",
            [
                add("mixed", longName="extra", attributeType="double", multi=True),
                set_attr("mixed.extra[2]", 5),
            ],
            added("mixed", "extra") + plug("mixed.extra[2]"),
        ),
        (
            "add a multi of any index",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="message",
                    multi=True,
                    indexMatters=False,
                )
            ],
            added("mixed", "extra"),
        ),
        (
            "add a compound",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="compound",
                    numberOfChildren=2,
                ),
                add("mixed", longName="extraA", attributeType="double", parent="extra"),
                add(
                    "mixed",
                    longName="extraB",
                    attributeType="long",
                    parent="extra",
                    defaultValue=4,
                ),
            ],
            added("mixed", "extra", "extraA", "extraB"),
        ),
        (
            "add half a compound",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="compound",
                    numberOfChildren=2,
                ),
                add("mixed", longName="extraA", attributeType="double", parent="extra"),
            ],
            added("mixed", "extra", "extraA"),
        ),
        (
            "add a child too many",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="compound",
                    numberOfChildren=1,
                ),
                add("mixed", longName="extraA", attributeType="double", parent="extra"),
                add("mixed", longName="extraB", attributeType="double", parent="extra"),
            ],
            added("mixed", "extra", "extraB"),
        ),
        (
            "add a child of a missing parent",
            [
                add(
                    "mixed",
                    longName="extraA",
                    attributeType="double",
                    parent="noSuchParent",
                )
            ],
            added("mixed", "extraA"),
        ),
        (
            "add a double3",
            [
                add("mixed", longName="extra", attributeType="double3"),
                add("mixed", longName="extraX", attributeType="double", parent="extra"),
                add("mixed", longName="extraY", attributeType="double", parent="extra"),
                add("mixed", longName="extraZ", attributeType="double", parent="extra"),
                set_attr("mixed.extra", 1, 2, 3),
            ],
            added("mixed", "extra", "extraY"),
        ),
        (
            "add a color",
            [
                add(
                    "mixed", longName="extra", attributeType="float3", usedAsColor=True
                ),
                add("mixed", longName="extraR", attributeType="float", parent="extra"),
                add("mixed", longName="extraG", attributeType="float", parent="extra"),
                add("mixed", longName="extraB", attributeType="float", parent="extra"),
            ],
            added("mixed", "extra", "extraR"),
        ),
        (
            "add a long2",
            [
                add("mixed", longName="extra", attributeType="long2"),
                add("mixed", longName="extraA", attributeType="long", parent="extra"),
                add("mixed", longName="extraB", attributeType="long", parent="extra"),
            ],
            added("mixed", "extra"),
        ),
        (
            "add matrices",
            [
                add("mixed", longName="extraAt", attributeType="matrix"),
                add("mixed", longName="extraDt", dataType="matrix"),
            ],
            added("mixed", "extraAt", "extraDt"),
        ),
        (
            "add arrays",
            [
                add("mixed", longName="extraDoubles", dataType="doubleArray"),
                add("mixed", longName="extraStrings", dataType="stringArray"),
                add("mixed", longName="extraInts", dataType="Int32Array"),
            ],
            added("mixed", "extraDoubles", "extraStrings", "extraInts"),
        ),
        (
            "add a nice name and a category",
            [add("mixed", longName="extra", niceName="Extra Nice", category="tagged")],
            added("mixed", "extra")
            + [
                ("attributeQuery", ["extra"], {"node": "mixed", "niceName": True}),
                ("attributeQuery", ["extra"], {"node": "mixed", "categories": True}),
            ],
        ),
        ("add a name Maya has", [add("mixed", longName="translateX")], added("mixed")),
        (
            "add a short name Maya has",
            [add("mixed", longName="extra", shortName="tx")],
            added("mixed", "extra"),
        ),
        (
            "add a name the file added",
            [add("shown", longName="choice")],
            added("shown"),
        ),
        ("add a name with a space", [add("mixed", longName="ex tra")], added("mixed")),
        (
            "add a name with a digit first",
            [add("mixed", longName="1extra")],
            added("mixed"),
        ),
        ("add no name", [add("mixed")], added("mixed")),
        (
            "add a type Maya lacks",
            [add("mixed", longName="extra", attributeType="noSuchType")],
            added("mixed"),
        ),
        (
            "add to two nodes",
            [("addAttr", ["mixed", "direct"], {"longName": "extra"})],
            added("mixed", "extra") + added("direct", "extra"),
        ),
        (
            "add to a locked node",
            [("lockNode", ["mixed"], {}), add("mixed", longName="extra")],
            added("mixed", "extra"),
        ),
        (
            "add negative limits",
            [
                add(
                    "mixed",
                    longName="extra",
                    attributeType="float",
                    minValue=-4,
                    maxValue=-1,
                )
            ],
            added("mixed", "extra"),
        ),
        (
            "add a maximum below zero",
            [add("mixed", longName="extra", maxValue=-2)],
            added("mixed", "extra"),
        ),
        (
            "add a default past the limits with zero in them",
            [add("mixed", longName="extra", minValue=-1, maxValue=6, defaultValue=-8)],
            added("mixed", "extra"),
        ),
        (
            "connect a number to a message",
            [
                add("mixed", longName="link", attributeType="message"),
                connect("direct.translateX", "mixed.link"),
            ],
            [("listConnections", ["mixed"], {"connections": True, "plugs": True})],
        ),
        (
            "add a default past the limits",
            [add("mixed", longName="extra", minValue=5, maxValue=10, defaultValue=20)],
            added("mixed", "extra"),
        ),
        (
            "add to two nodes, the second locked",
            [
                ("lockNode", ["direct"], {}),
                ("addAttr", ["mixed", "direct"], {"longName": "extra"}),
            ],
            added("mixed", "extra") + added("direct", "extra"),
        ),
        (
            "add to two nodes, the first locked",
            [
                ("lockNode", ["mixed"], {}),
                ("addAttr", ["mixed", "direct"], {"longName": "extra"}),
            ],
            added("mixed", "extra") + added("direct", "extra"),
        ),
        (
            "add to two locked nodes",
            [
                ("lockNode", ["mixed", "direct"], {}),
                ("addAttr", ["mixed", "direct"], {"longName": "extra"}),
            ],
            added("mixed", "extra") + added("direct", "extra"),
        ),
        (
            "add to two nodes, one has the name",
            [
                add("direct", longName="extra", attributeType="long"),
                ("addAttr", ["mixed", "direct"], {"longName": "extra"}),
            ],
            added("mixed", "extra") + added("direct", "extra"),
        ),
        ("add to a missing node", [add("noSuchNode", longName="extra")], []),
        (
            "add to a default node",
            [add("lambert1", longName="extra")],
            added("lambert1", "extra"),
        ),
        ("add to a camera", [add("persp", longName="extra")], added("persp", "extra")),
        (
            "add then connect",
            [add("mixed", longName="extra"), connect(S + "scaleX", "mixed.extra")],
            added("mixed", "extra") + wires("mixed.extra"),
        ),
        (
            "add then set and lock",
            [
                add("mixed", longName="extra", keyable=True),
                set_attr("mixed.extra", 2.5, lock=True),
            ],
            added("mixed", "extra") + plug("mixed.extra"),
        ),
        (
            "edit an added attribute",
            [("addAttr", ["shown.ranged"], {"edit": True, "maxValue": 5})],
            added("shown", "ranged"),
        ),
        ("delete", [delete("shown.hiddenOne")], added("shown", "hiddenOne")),
        (
            "delete by a flag",
            [delete("shown", attribute="hiddenOne")],
            added("shown", "hiddenOne"),
        ),
        ("delete a value", [delete("shown.choice")], added("shown", "choice")),
        (
            "delete a connected destination",
            [delete("shown.driven")],
            added("shown", "driven") + wires(S + "scaleX"),
        ),
        (
            "delete a connected source",
            [delete("kinds.heldString")],
            added("kinds", "heldString") + wires("picked.input[6]"),
        ),
        (
            "delete a compound",
            [delete("shown.tint")],
            added("shown", "tint", "tintR") + wires("picked.input[20]"),
        ),
        ("delete a child", [delete("shown.tintR")], added("shown", "tint", "tintR")),
        (
            "delete a multi",
            [delete("compounds.numbers")],
            added("compounds", "numbers"),
        ),
        (
            "delete an element",
            [delete("compounds.numbers[0]")],
            added("compounds", "numbers") + plug("compounds.numbers"),
        ),
        ("delete an attribute Maya has", [delete("mixed.translateX")], added("mixed")),
        (
            "delete a missing attribute",
            [delete("shown.noSuchAttribute")],
            added("shown"),
        ),
        ("delete a node name", [delete("shown")], added("shown")),
        (
            "delete a locked attribute",
            [set_attr("shown.hiddenOne", lock=True), delete("shown.hiddenOne")],
            added("shown", "hiddenOne"),
        ),
        (
            "delete on a locked node",
            [("lockNode", ["shown"], {}), delete("shown.hiddenOne")],
            added("shown", "hiddenOne"),
        ),
        (
            "delete an attribute that drives a locked plug",
            [
                add("mixed", longName="power"),
                set_attr("mixed.power", 4),
                add("direct", longName="taker"),
                connect("mixed.power", "direct.taker"),
                set_attr("direct.taker", lock=True),
                delete("mixed.power"),
            ],
            added("mixed") + added("direct", "taker") + plug("direct.taker"),
        ),
        (
            "delete a message",
            [delete("shown.link")],
            added("shown", "link") + wires(S + "message"),
        ),
        (
            "delete two",
            [delete("shown.hiddenOne", "shown.noRead")],
            added("shown", "hiddenOne", "noRead"),
        ),
        (
            "delete then add again",
            [
                delete("shown.hiddenOne"),
                add("shown", longName="hiddenOne", attributeType="long"),
            ],
            added("shown", "hiddenOne"),
        ),
        (
            "add then delete",
            [add("mixed", longName="extra"), delete("mixed.extra")],
            added("mixed", "extra"),
        ),
        (
            "set after a disconnect",
            [
                disconnect(S + "translateX", "direct.translateX"),
                set_attr("direct.translateX", 9),
            ],
            wires("direct.translateX"),
        ),
        (
            "add then set on a bare node",
            [
                add("direct", longName="extra", attributeType="double"),
                set_attr("direct.extra", 2),
            ],
            added("direct", "extra"),
        ),
        (
            "delete an animated node",
            [remove("timed")],
            tree("timed", "timed_translateX", "timed_rotateZ")
            + kinds("animCurve", "unitConversion"),
        ),
        (
            "delete an animation curve",
            [remove("timed_translateX")],
            tree("timed", "timed_translateX") + plug("timed.translateX"),
        ),
        (
            "delete a rotation curve",
            [remove("timed_rotateZ")],
            tree("timed") + plug("timed.rotateZ") + kinds("unitConversion"),
        ),
        (
            "delete a driver",
            [remove("source1")],
            tree("direct", "whole", "chained", "crossed", "shown", "mixedSet", "picked")
            + wires("direct.translateX", "whole.translate", "crossed.scaleY")
            + kinds("unitConversion")
            + members("mixedSet"),
        ),
        (
            "delete a driven node",
            [remove("crossed")],
            tree("source1", "crossed") + kinds("unitConversion"),
        ),
        (
            "delete a node in a chain",
            [remove("direct")],
            tree("source1", "chained") + wires("chained.translateZ"),
        ),
        (
            "delete a mesh in sets",
            [remove("block")],
            tree("faceSet", "vertexSet", "mixedSet", "groupId1", "kinds", "picked")
            + kinds("objectSet", "groupId")
            + members("mixedSet"),
        ),
        (
            "delete a component set",
            [remove("faceSet")],
            tree("faceSet", "groupId1", "blockShape") + kinds("objectSet", "groupId"),
        ),
        (
            "delete a group id",
            [remove("groupId1")],
            tree("faceSet", "groupId1", "blockShape")
            + kinds("objectSet", "groupId")
            + members("faceSet"),
        ),
        (
            "delete a listed shader",
            [remove("listedLambert")],
            tree("listedLambert", "defaultShaderList1")
            + [("ls", [], {"materials": True})],
        ),
        (
            "delete textures",
            [remove("listedChecker"), remove("plainFile")],
            tree("plainFile", "defaultTextureList1") + [("ls", [], {"textures": True})],
        ),
        (
            "delete a conversion",
            [remove("unitConversion1")],
            tree("unitConversion1", "source1")
            + wires("crossed.scaleY")
            + kinds("unitConversion"),
        ),
        (
            "delete a node with added attributes",
            [remove("kinds")],
            tree("kinds", "picked", "blockShape"),
        ),
        (
            "delete a node of many inputs",
            [remove("picked")],
            tree("picked", "kinds", "compounds", "source1"),
        ),
        (
            "delete two drivers",
            [remove("source1", "kinds")],
            tree("picked", "compounds") + kinds("unitConversion"),
        ),
        ("edit minimum", [edit(R, minValue=0)], edited(R)),
        ("edit maximum", [edit(R, maxValue=5)], edited(R)),
        ("edit maximum below default", [edit(R, maxValue=0.8)], edited(R)),
        ("edit minimum above value", [edit(R, minValue=1.5)], edited(R)),
        ("edit soft limits", [edit(R, softMinValue=0.6, softMaxValue=1.8)], edited(R)),
        ("edit soft beyond hard", [edit(R, softMaxValue=3)], edited(R)),
        ("edit default", [edit(R, defaultValue=1.25)], edited(R)),
        ("edit default beyond", [edit(R, defaultValue=4)], edited(R)),
        ("edit no minimum", [edit(R, hasMinValue=False)], edited(R)),
        ("edit no soft maximum", [edit(R, hasSoftMaxValue=False)], edited(R)),
        ("edit nice name", [edit(R, niceName="Range It")], edited(R)),
        ("edit keyable", [edit(R, keyable=True)], edited(R)),
        ("edit hidden", [edit(R, hidden=True)], edited(R)),
        ("edit storable", [edit(R, storable=False)], edited(R)),
        (
            "edit used as color",
            [edit("shown.tint", usedAsColor=False)],
            edited("shown.tint"),
        ),
        (
            "edit enum names",
            [edit("shown.choice", enumName="a:b:c")],
            edited("shown.choice"),
        ),
        (
            "edit enum names with values",
            [edit("shown.choice", enumName="off=0:on=5")],
            edited("shown.choice"),
        ),
        (
            "edit angle maximum",
            [edit("shown.turn", maxValue=0.5)],
            edited("shown.turn"),
        ),
        (
            "edit built-in",
            [edit("shown.translateX", minValue=0)],
            edited("shown.translateX"),
        ),
        ("edit missing", [edit("shown.noSuchAttribute", minValue=0)], NAMES),
        (
            "edit child",
            [edit("shown.tintR", minValue=0, maxValue=1)],
            edited("shown.tintR"),
        ),
        ("edit long name", [edit(R, longName="other")], edited(R)),
        ("edit locked node", [lock("shown"), edit(R, maxValue=3)], edited(R)),
        (
            "connect angles twice",
            [
                connect(S + "rotateX", "mixed.scaleY"),
                connect(S + "rotateY", "mixed.scaleZ"),
            ],
            wires("mixed.scaleY", "mixed.scaleZ"),
        ),
        (
            "connect a number to an angle",
            [connect(S + "scaleX", "mixed.rotateX")],
            wires("mixed.rotateX"),
        ),
        (
            "connect an angle to a float",
            [connect(S + "rotateX", "shown.tintR")],
            wires("shown.tintR"),
        ),
        (
            "connect angles to numbers",
            [connect(S + "rotate", "mixed.scale")],
            wires("mixed.scale", "mixed.scaleX"),
        ),
        (
            "force over a conversion",
            [connect(S + "scaleX", "crossed.scaleY", force=True)],
            wires("crossed.scaleY") + tree("unitConversion1"),
        ),
        (
            "force a conversion over a conversion",
            [connect(S + "rotateZ", "crossed.scaleY", force=True)],
            wires("crossed.scaleY") + tree("unitConversion1"),
        ),
        (
            "disconnect an angle from a number",
            [
                connect(S + "rotateX", "mixed.scaleY"),
                disconnect(S + "rotateX", "mixed.scaleY"),
            ],
            wires("mixed.scaleY"),
        ),
        ("nothing selected", [], SELECTED),
        ("select", [select("mixed")], SELECTED),
        ("select several", [select("mixed", "shown")], SELECTED),
        ("select a list", [select(["shown", "mixed"])], SELECTED),
        ("select add", [select("mixed"), select("shown", add=True)], SELECTED),
        (
            "select add again",
            [select("mixed", "shown"), select("mixed", add=True)],
            SELECTED,
        ),
        (
            "select deselect",
            [select("mixed", "shown"), select("mixed", deselect=True)],
            SELECTED,
        ),
        (
            "select toggle",
            [select("mixed", "shown"), select("shown", "direct", toggle=True)],
            SELECTED,
        ),
        ("select clear", [select("mixed"), select(clear=True)], SELECTED),
        ("select replace", [select("mixed"), select("shown", replace=True)], SELECTED),
        ("select no name", [select("mixed"), select()], SELECTED),
        ("select a pattern", [select("s*")], SELECTED),
        ("select missing", [select("noSuchNode")], SELECTED),
        ("select a set", [select("mixedSet")], SELECTED),
        ("select a set unexpanded", [select("mixedSet", noExpand=True)], SELECTED),
        (
            "select components",
            [select("block.f[0:1]")],
            SELECTED + [("ls", [], {"selection": True, "flatten": True})],
        ),
        ("select a plug", [select("mixed.translateX")], SELECTED),
        ("select a hierarchy", [select("block", hierarchy=True)], SELECTED),
        ("select every dag node", [select(allDagObjects=True)], SELECTED),
        ("create selects", [create("transform", name="made")], SELECTED),
        ("create a shape selects", [create("mesh", name="madeShape")], SELECTED),
        (
            "create without selecting",
            [select("mixed"), create("transform", name="made", skipSelect=True)],
            SELECTED,
        ),
        ("delete the selection", [select("mixed"), remove()], tree("mixed") + SELECTED),
        (
            "delete a selected node",
            [select("mixed", "shown"), remove("mixed")],
            SELECTED,
        ),
        (
            "rename the selection",
            [select("mixed"), ("rename", ["renamed"], {})],
            tree("renamed") + SELECTED,
        ),
        (
            "rename a selected node",
            [select("mixed"), ("rename", ["mixed", "renamed"], {})],
            SELECTED,
        ),
        (
            "parent the selection",
            [select("mixed", "shown"), parent(relative=True)],
            tree("mixed") + SELECTED,
        ),
        (
            "parent under the selection",
            [select("shown"), parent("mixed", relative=True)],
            tree("mixed") + SELECTED,
        ),
        (
            "lock the selection",
            [select("mixed"), ("lockNode", [], {"lock": True})],
            node("mixed"),
        ),
        (
            "add to the selection",
            [select("mixed"), ("addAttr", [], {"longName": "extra"})],
            added("mixed", "extra"),
        ),
        (
            "queries of the selection",
            [select("block")],
            [
                ("listRelatives", [], {}),
                ("listConnections", [], {}),
                ("listAttr", [], {"userDefined": True}),
                ("nodeType", [], {}),
                ("lockNode", [], {"query": True}),
            ],
        ),
        (
            "set of the selection",
            [select("mixed", "shown"), sets(name="bag")],
            members("bag") + SELECTED,
        ),
        (
            "make a set",
            [sets("mixed", "shown", name="bag")],
            members("bag") + tree("bag"),
        ),
        (
            "make an empty set",
            [sets(empty=True, name="bag")],
            members("bag") + tree("bag"),
        ),
        ("make a set of nothing", [sets(name="bag")], members("bag") + tree("bag")),
        ("make a shading group", [SG], members("paintSG") + tree("paintSG") + LIGHTS),
        (
            "make a shading group with no flag",
            [sets(renderable=True, empty=True, name="paintSG")],
            members("paintSG") + tree("paintSG") + LIGHTS,
        ),
        ("add to a set", [sets("shown", addElement="mixedSet")], members("mixedSet")),
        (
            "add to a set in edit",
            [sets("shown", edit=True, addElement="mixedSet")],
            members("mixedSet"),
        ),
        (
            "add a member again",
            [sets("source1", addElement="mixedSet")],
            members("mixedSet"),
        ),
        (
            "remove from a set",
            [sets("source1", remove="mixedSet")],
            members("mixedSet"),
        ),
        (
            "remove a component",
            [sets("block.e[1]", remove="mixedSet")],
            members("mixedSet"),
        ),
        (
            "add a component",
            [sets("block.f[3]", addElement="faceSet")],
            members("faceSet"),
        ),
        (
            "force an element",
            [SG, sets("block", edit=True, forceElement="paintSG")],
            members("paintSG", "initialShadingGroup")
            + [
                (
                    "listConnections",
                    ["blockShape"],
                    {"connections": True, "plugs": True},
                )
            ],
        ),
        (
            "force a shape",
            [SG, sets("blockShape", edit=True, forceElement="paintSG")],
            members("paintSG", "initialShadingGroup"),
        ),
        (
            "force faces",
            [SG, sets("block.f[0:1]", edit=True, forceElement="paintSG")],
            members("paintSG", "initialShadingGroup"),
        ),
        (
            "force into the initial group",
            [sets("block", edit=True, forceElement="initialShadingGroup")],
            members("initialShadingGroup"),
        ),
        (
            "add to a shading group",
            [SG, sets("block", addElement="paintSG")],
            members("paintSG", "initialShadingGroup"),
        ),
        (
            "make a shader",
            [shading("lambert", asShader=True)],
            tree("lambert2") + [("ls", [], {"materials": True})],
        ),
        (
            "make a named shader",
            [shading("lambert", asShader=True, name="paint")],
            tree("paint") + [("ls", [], {"materials": True})] + SELECTED,
        ),
        (
            "make a texture",
            [shading("file", asTexture=True)],
            tree("file1") + [("ls", [], {"textures": True})],
        ),
        (
            "make a utility",
            [shading("multiplyDivide", asUtility=True)],
            tree("multiplyDivide1"),
        ),
        (
            "make a light",
            [shading("pointLight", asLight=True)],
            tree("pointLight1") + members("defaultLightSet"),
        ),
        ("make a shader of another type", [shading("transform", asShader=True)], NAMES),
        (
            "make a shader with a group",
            [
                shading("lambert", asShader=True, name="paint"),
                SG,
                connect("paint.outColor", "paintSG.surfaceShader"),
                sets("block", edit=True, forceElement="paintSG"),
            ],
            members("paintSG", "initialShadingGroup")
            + [
                (
                    "listConnections",
                    ["blockShape"],
                    {"connections": True, "plugs": True},
                )
            ],
        ),
        (
            "parent keeping the place under a rotated group",
            [
                set_attr("block.rotateY", 90),
                set_attr("block.translateX", 2),
                parent("mixed", "block"),
            ],
            placed("mixed"),
        ),
        (
            "parent to the world keeping the place",
            [
                parent("mixed", "block", relative=True),
                set_attr("block.translateX", 2),
                parent("mixed", world=True),
            ],
            placed("mixed"),
        ),
    ],
    "names": [
        ("rename", [("rename", ["|grpA|cube", "box"], {})], NAMES),
        ("rename to a sibling", [("rename", ["grpA", "grpB"], {})], NAMES),
        ("rename to a cousin", [("rename", ["|grpA|cube", "cube"], {})], NAMES),
        ("rename to itself", [("rename", ["grpA", "grpA"], {})], NAMES),
        ("rename with a number", [("rename", ["grpA", "grp7"], {})], NAMES),
        (
            "rename twice to one name",
            [("rename", ["grpA", "crate"], {}), ("rename", ["grpB", "crate"], {})],
            NAMES,
        ),
        ("rename out of a namespace", [("rename", ["ns:target", "aim"], {})], NAMES),
        ("rename in a namespace", [("rename", ["ns:target", "ns:aim"], {})], NAMES),
        ("rename into a namespace", [("rename", ["grpA", "ns:crate"], {})], NAMES),
        (
            "rename into a new namespace",
            [("rename", ["grpA", "other:crate"], {})],
            NAMES,
        ),
        ("rename to the root", [("rename", ["ns:target", ":aim"], {})], NAMES),
        ("rename with a space", [("rename", ["grpA", "a b"], {})], NAMES),
        ("rename with a digit first", [("rename", ["grpA", "1abc"], {})], NAMES),
        ("rename to nothing", [("rename", ["grpA", ""], {})], NAMES),
        ("rename with a path", [("rename", ["grpA", "|grpB|crate"], {})], NAMES),
        ("rename a shape", [("rename", ["|grpA|cube|cubeShape", "thing"], {})], NAMES),
        (
            "rename ignoring the shape",
            [("rename", ["|grpA|cube", "box"], {"ignoreShape": True})],
            NAMES,
        ),
        ("rename a set", [("rename", ["cubeSet", "members"], {})], NAMES),
        ("rename a camera", [("rename", ["persp", "view"], {})], NAMES),
        ("rename a default node", [("rename", ["lambert1", "paint"], {})], NAMES),
        ("rename a layer manager", [("rename", ["layerManager", "x"], {})], NAMES),
        (
            "set the default layer",
            [set_attr("defaultLayer.visibility", 0)],
            plug("defaultLayer.visibility"),
        ),
        (
            "disconnect a layer from its manager",
            [
                disconnect(
                    "layerManager.displayLayerId[0]", "defaultLayer.identification"
                )
            ],
            wires("defaultLayer.identification"),
        ),
        (
            "connect under the elements of a multi",
            [connect("grpA.translateX", "|grpA|cube|cubeShape.controlPoints.xValue")],
            [("listConnections", ["grpA"], {"connections": True, "plugs": True})],
        ),
        (
            "ask names Maya cannot read",
            [("rename", ["bad name!", "x"], {})],
            [
                ("ls", ["bad name!"], {}),
                ("ls", ["1lead"], {}),
                ("objExists", ["bad name!"], {}),
                ("listRelatives", ["1lead"], {}),
                ("listConnections", ["bad name!"], {}),
                ("lockNode", ["1lead"], {"query": True}),
                ("listAttr", ["bad name!"], {}),
            ],
        ),
        ("rename a missing node", [("rename", ["noSuchNode", "x"], {})], NAMES),
        ("rename a name of two", [("rename", ["cube", "box"], {})], NAMES),
        ("rename one word", [("rename", ["grpA"], {})], NAMES),
        (
            "rename to a default name",
            [("rename", ["grpA", "lambert1"], {})],
            NAMES,
        ),
        ("set a name of two", [set_attr("cube.translateX", 1)], []),
        (
            "connect by paths",
            [connect("|grpA|cube.translateX", "|grpB|cube.translateX")],
            wires("|grpB|cube.translateX"),
        ),
        (
            "connect a name of two",
            [connect("cube.translateX", "ns:target.translateX")],
            [],
        ),
        (
            "connect a length to a number in centimetres",
            [connect("|grpA|cube.translateX", "ns:target.scaleX")],
            wires("ns:target.scaleX"),
        ),
        (
            "connect an angle to a number in degrees",
            [connect("|grpA|cube.rotateX", "ns:target.scaleX")],
            wires("ns:target.scaleX"),
        ),
        (
            "connect a length to an angle in centimetres",
            [connect("|grpA|cube.translateX", "ns:target.rotateX")],
            wires("ns:target.rotateX"),
        ),
        (
            "disconnect a constraint",
            [
                disconnect(
                    "grpA_parentConstraint1.constraintTranslateX", "grpA.translateX"
                )
            ],
            wires("grpA.translateX"),
        ),
        ("create a transform", [create("transform")], tree("transform1")),
        (
            "create a named transform",
            [create("transform", name="fresh")],
            tree("fresh"),
        ),
        (
            "create two",
            [create("transform"), create("transform")],
            tree("transform1", "transform2"),
        ),
        (
            "create under a parent",
            [create("transform", name="kid", parent="grpA")],
            tree("kid", "grpA"),
        ),
        (
            "create under a path",
            [create("transform", name="kid", parent="|grpB|cube")],
            tree("kid", "|grpB|cube"),
        ),
        (
            "create a name used under another parent",
            [create("transform", name="grpA", parent="grpB")],
            tree("|grpA", "|grpB|grpA", "|grpA|cube", "grpA_parentConstraint1", "grpB"),
        ),
        (
            "create a name used at the same place",
            [create("transform", name="grpA")],
            tree("grpA", "grpA1"),
        ),
        (
            "create a name used twice",
            [create("transform", name="cube")],
            tree("|cube", "|grpA|cube"),
        ),
        (
            "create a name used twice under",
            [create("transform", name="cube", parent="grpA")],
            tree("cube1", "|grpA|cube", "grpA"),
        ),
        (
            "create a dg name on a dag node",
            [create("transform", name="cubeSet")],
            tree("cubeSet", "cubeSet1"),
        ),
        (
            "create a dag name on a dg node",
            [create("network", name="grpA")],
            tree("grpA", "grpA1"),
        ),
        ("create a dg node", [create("multiplyDivide")], tree("multiplyDivide1")),
        (
            "create two dg nodes",
            [create("network"), create("network", name="network1")],
            tree("network1", "network2"),
        ),
        (
            "create a numbered name",
            [create("polyCube", name="polyCube2"), create("network", name="polyCube")],
            tree("polyCube2", "polyCube3", "polyCube"),
        ),
        ("create a shape", [create("locator")], tree("locator1", "locatorShape1")),
        (
            "create a named shape",
            [create("locator", name="spot")],
            tree("spot", "locator1"),
        ),
        (
            "create a shape named Shape",
            [create("locator", name="spotShape")],
            tree("spot", "spotShape"),
        ),
        (
            "create a shape under a parent",
            [create("locator", name="extraShape", parent="grpA")],
            tree("extraShape", "grpA"),
        ),
        (
            "create a shape whose transform a node names",
            [create("locator", name="grpA_parentConstraint1Shape")],
            tree(
                "|grpA_parentConstraint1",
                "grpA|grpA_parentConstraint1",
                "grpA_parentConstraint1Shape",
            ),
        ),
        (
            "create a mesh",
            [create("mesh")],
            tree("polySurface1", "polySurfaceShape1"),
        ),
        (
            "create two shapes",
            [create("locator"), create("locator"), create("locator", name="locator1")],
            tree("locator1", "locator2", "locator3", "locatorShape2"),
        ),
        (
            "create with bad characters",
            [
                create("transform", name="a b"),
                create("transform", name="1a"),
                create("transform", name="|x|y"),
                create("transform", name=""),
                create("transform", name="12"),
            ],
            tree("a_b", "a", "x_y"),
        ),
        (
            "create in a namespace",
            [
                create("transform", name="ns:fresh"),
                create("transform", name="ns:target"),
            ],
            tree("ns:fresh", "ns:target", "ns:target1"),
        ),
        (
            "create in a new namespace",
            [create("transform", name="other:fresh")],
            tree("other:fresh")
            + [("namespaceInfo", [], {"listOnlyNamespaces": True, "recurse": True})],
        ),
        (
            "create under a missing parent",
            [create("transform", name="lost", parent="nothing")],
            tree("lost"),
        ),
        (
            "create a dg node with a parent",
            [create("network", name="held", parent="grpA")],
            tree("held", "grpA"),
        ),
        ("create an unknown type", [create("noSuchType")], tree("unknown1")),
        (
            "create a shared node",
            [
                create("transform", name="persp", shared=True),
                create("network", name="common", shared=True),
                create("network", name="common", shared=True),
            ],
            tree("common", "persp"),
        ),
        (
            "create under a shape",
            [create("transform", name="inner", parent="|grpA|cube|cubeShape")],
            tree("inner"),
        ),
        (
            "create under a locked node",
            [lock("grpB"), create("transform", name="kid", parent="grpB")],
            tree("kid", "grpB"),
        ),
        (
            "create then use",
            [
                create("transform", name="fresh"),
                set_attr("fresh.translateX", 2),
                add("fresh", longName="extra", attributeType="double"),
                set_attr("fresh.extra", 3),
                connect("fresh.translateY", "grpB.translateY"),
                lock("fresh"),
            ],
            tree("fresh") + plug("fresh.translateX", "fresh.extra") + node("fresh"),
        ),
        (
            "create with skipSelect",
            [create("transform", name="fresh", skipSelect=True)],
            tree("fresh"),
        ),
        ("create a set", [create("objectSet", name="bag")], tree("bag")),
        (
            "create a layer",
            [create("displayLayer", name="layer")],
            tree("layer", "layerManager"),
        ),
        ("create a camera", [create("camera")], tree("camera1", "cameraShape1")),
        (
            "create a light",
            [create("pointLight")],
            tree("pointLight1", "pointLightShape1", "defaultLightSet", "lightLinker1"),
        ),
        (
            "create a shading group",
            [create("shadingEngine", name="paintSG")],
            tree("paintSG", "renderPartition", "lightLinker1"),
        ),
        (
            "create a shader",
            [create("lambert", name="paint")],
            tree("paint", "defaultShaderList1"),
        ),
        (
            "create joints",
            [create("joint", name="bone"), create("joint", name="tip", parent="bone")],
            tree("bone", "tip"),
        ),
        (
            "create an animation curve",
            [create("animCurveTL", name="curve")],
            tree("curve"),
        ),
        ("create no type", [("createNode", [], {})], tree()),
        (
            "create numbered past a name used elsewhere",
            [
                create("transform", name="cube1"),
                create("transform", name="cube", parent="grpA"),
            ],
            tree("cube1", "cube2"),
        ),
        (
            "create a shape named Shape twice",
            [create("locator", name="spotShape"), create("locator", name="spotShape")],
            tree("spot", "spot1", "spotShape", "spotShape1"),
        ),
        (
            "delete a default node and another",
            [remove("lambert1", "grpB")],
            tree("grpB"),
        ),
        (
            "delete a node and a locked one",
            [lock("grpB"), remove("ns:target", "grpB")],
            tree("grpB", "ns:target"),
        ),
        (
            "create a shape in a namespace",
            [create("nurbsCurve", name="noNs:ks")],
            tree("noNs:ks", "noNs:curve1"),
        ),
        (
            "lock a pattern",
            [("lockNode", ["grp*"], {"lock": True})],
            [("lockNode", ["grp*"], {"query": True, "lock": True})] + NAMES,
        ),
        (
            "ask the bin membership",
            [
                create("multiplyDivide", name="binned"),
                set_attr("grpA.binMembership", "", type="string"),
            ],
            [
                ("getAttr", ["binned.binMembership"], {}),
                ("getAttr", ["grpA.binMembership"], {}),
            ],
        ),
        (
            "set the order of the default layer",
            [
                set_attr("defaultLayer.displayOrder", 2),
                set_attr("defaultLayer.hideOnPlayback", 1),
            ],
            [
                ("getAttr", ["defaultLayer.displayOrder"], {}),
                ("getAttr", ["defaultLayer.hideOnPlayback"], {}),
            ],
        ),
        (
            "list the attributes of a pattern",
            [add("grpA", longName="extra")],
            [("listAttr", ["grp*"], {"userDefined": True})],
        ),
        (
            "parent a shape to the world",
            [parent("|grpA|cube|cubeShape", world=True, relative=True, shape=True)],
            tree("cubeShape"),
        ),
        (
            "delete the last member of a set with a message in it",
            [
                connect("ns:target.message", "cubeSet.dsm", nextAvailable=True),
                remove("grpA", "grpB"),
            ],
            tree("cubeSet", "ns:target"),
        ),
        (
            "connect a half into a whole number",
            [
                add("grpA", longName="whole", attributeType="short"),
                set_attr("grpB.translateX", 0.5),
                connect("grpB.translateX", "grpA.whole"),
            ],
            [("getAttr", ["grpA.whole"], {})],
        ),
        (
            "connect and lock the next element",
            [
                connect(
                    "|grpA|cube.message", "cubeSet.dsm", nextAvailable=True, lock=True
                )
            ],
            [
                ("listConnections", ["cubeSet"], {"connections": True, "plugs": True}),
                ("getAttr", ["cubeSet.dagSetMembers"], {"lock": True}),
            ],
        ),
        (
            "create a shared dg node over a default node",
            [create("network", name="lambert1", shared=True)],
            [("ls", [], {"type": "network"})],
        ),
        (
            "list the connections of a pattern",
            [],
            [("listConnections", ["poly*"], {"connections": True, "plugs": True})],
        ),
        (
            "ask a plug of a name a shape shares",
            [("rename", ["ns:targetShape", "cube"], {})],
            [
                ("getAttr", ["cube.localPositionX"], {}),
                ("objExists", ["cube.localPositionX"], {}),
            ],
        ),
        (
            "delete a locked node and a default one",
            [lock("grpB"), remove("grpB", "renderLayerManager")],
            tree("grpB"),
        ),
        (
            "rename to a shared name and ask it",
            [("rename", ["ns:targetShape", "cubeShape"], {})],
            [("ls", ["cubeShape"], {"long": True}), ("ls", ["cubeShape"], {})],
        ),
        (
            "create a shared node over a default node",
            [create("transform", name="lambert1", shared=True)],
            tree("lambert2"),
        ),
        (
            "create a shared node over a node",
            [create("locator", name="grpA", shared=True)],
            tree("grpA"),
        ),
        (
            "connect a message into a set",
            [
                connect(
                    "|grpA|cube|cubeShape.message", "cubeSet.dsm", nextAvailable=True
                )
            ],
            [
                ("listRelatives", ["cubeSet"], {"parent": True, "fullPath": True}),
                ("listRelatives", ["cubeSet"], {"children": True, "fullPath": True}),
            ]
            + members("cubeSet"),
        ),
        (
            "delete the source of a locked plug",
            [
                create("transform", name="giver"),
                create("transform", name="held"),
                set_attr("giver.translateX", 4),
                connect("giver.translateX", "held.translateX"),
                set_attr("held.translateX", lock=True),
                remove("giver"),
            ],
            tree("giver", "held") + plug("held.translateX"),
        ),
        (
            "delete the last shape",
            [remove("ns:targetShape"), remove("|grpB|cube|cubeShape")],
            tree("ns:target", "|grpB|cube", "polyCube2"),
        ),
        (
            "delete a group",
            [remove("grpB")],
            tree("grpB", "cube", "cubeShape", "polyCube2", "cubeSet", "ns:target")
            + members("cubeSet"),
        ),
        (
            "delete a shape",
            [remove("|grpA|cube|cubeShape")],
            tree("|grpA|cube", "polyCube1", "cubeShape"),
        ),
        (
            "delete a leaf",
            [remove("|grpA|cube")],
            tree("grpA", "polyCube1", "cube", "ns:target") + members("cubeSet"),
        ),
        (
            "delete a constraint",
            [remove("grpA_parentConstraint1")],
            tree("grpA", "ns:target", "grpA_parentConstraint1")
            + plug("grpA.translateX"),
        ),
        (
            "delete a constraint target",
            [remove("ns:target")],
            tree("grpA_parentConstraint1", "grpA", "ns:target", "|grpA|cube"),
        ),
        (
            "delete a history node",
            [remove("polyCube1")],
            tree("polyCube1", "|grpA|cube|cubeShape"),
        ),
        (
            "delete a set",
            [remove("cubeSet")],
            tree("cubeSet", "|grpA|cube"),
        ),
        (
            "delete the members of a set",
            [remove("|grpA|cube", "|grpB|cube")],
            tree("cubeSet", "grpA", "polyCube1"),
        ),
        (
            "delete default nodes",
            [
                remove("lambert1"),
                remove("persp"),
                remove("time1"),
                remove("defaultLayer"),
                remove("layerManager"),
                remove("lightLinker1"),
                remove("initialShadingGroup"),
                remove("defaultRenderLayer"),
            ],
            tree("lambert1", "persp", "defaultLayer", "layerManager"),
        ),
        ("delete a missing node", [remove("nothing")], tree()),
        ("delete one and a missing", [remove("grpB", "nothing")], tree("grpB")),
        ("delete a wildcard", [remove("cube*")], tree("grpA", "cubeSet")),
        ("delete a wildcard of nothing", [remove("nocube*")], tree()),
        ("delete a locked node", [lock("grpB"), remove("grpB")], tree("grpB")),
        (
            "delete the parent of a locked node",
            [lock("|grpB|cube"), remove("grpB")],
            tree("grpB"),
        ),
        (
            "delete a parent and its child",
            [remove("grpB", "|grpB|cube")],
            tree("grpB"),
        ),
        ("delete twice", [remove("grpB"), remove("grpB")], tree("grpB")),
        ("delete a plug", [remove("grpA.translateX")], tree("grpA")),
        (
            "delete a script node",
            [remove("uiConfigurationScriptNode")],
            tree("uiConfigurationScriptNode"),
        ),
        (
            "delete a namespaced shape",
            [remove("ns:targetShape")],
            tree("ns:target", "ns:targetShape"),
        ),
        ("delete a list", [("delete", [["grpB", "ns:targetShape"]], {})], tree("grpB")),
        ("delete nothing", [("delete", [], {})], tree()),
        ("delete a name several nodes have", [remove("cube")], tree("grpA", "grpB")),
        (
            "delete then create the name",
            [remove("grpB"), create("transform", name="grpB")],
            tree("grpB", "cube"),
        ),
        (
            "create then delete",
            [create("transform", name="fresh"), remove("fresh")],
            tree("fresh"),
        ),
        (
            "delete history",
            [("delete", ["|grpA|cube"], {"constructionHistory": True})],
            tree("polyCube1", "|grpA|cube"),
        ),
        (
            "parent under a group",
            [parent("ns:target", "grpB", relative=True)],
            tree("ns:target", "grpB", "grpA_parentConstraint1"),
        ),
        (
            "parent to the world",
            [parent("|grpA|cube", world=True, relative=True)],
            tree("|cube", "grpA", "|grpB|cube", "ns:target") + members("cubeSet"),
        ),
        (
            "parent a group",
            [parent("grpA", "grpB", relative=True)],
            tree("grpA", "grpB", "|grpB|grpA|cube", "|grpB|cube", "ns:target")
            + members("cubeSet"),
        ),
        (
            "parent under a later node",
            [parent("grpA", "ns:target", relative=True)],
            tree("grpA", "ns:target", "grpA_parentConstraint1"),
        ),
        (
            "parent onto a name",
            [parent("|grpB|cube", "grpA", relative=True)],
            tree("grpA", "grpB", "cube1", "|grpA|cube", "ns:target")
            + members("cubeSet"),
        ),
        (
            "parent two",
            [parent("grpA", "grpB", "ns:target", relative=True)],
            tree("grpA", "grpB", "ns:target"),
        ),
        (
            "parent a list",
            [("parent", [["grpA", "grpB"], "ns:target"], {"relative": True})],
            tree("ns:target"),
        ),
        (
            "parent under itself",
            [parent("grpA", "grpA", relative=True)],
            tree("grpA"),
        ),
        (
            "parent under its child",
            [parent("grpA", "|grpA|cube", relative=True)],
            tree("grpA"),
        ),
        (
            "parent a missing node",
            [parent("nothing", "grpA", relative=True)],
            tree("grpA"),
        ),
        (
            "parent to a missing node",
            [parent("grpA", "nothing", relative=True)],
            tree("grpA"),
        ),
        (
            "parent where it is",
            [parent("|grpA|cube", "grpA", relative=True)],
            tree("grpA"),
        ),
        (
            "parent to the world from the world",
            [parent("grpA", world=True, relative=True)],
            tree("grpA"),
        ),
        (
            "parent a shape",
            [parent("|grpA|cube|cubeShape", "grpB", relative=True)],
            tree("grpB", "|grpA|cube", "polyCube1"),
        ),
        (
            "parent a shape as a shape",
            [parent("|grpA|cube|cubeShape", "ns:target", relative=True, shape=True)],
            tree("ns:target", "|grpA|cube", "polyCube1"),
        ),
        (
            "parent a shape as a shape onto a name",
            [parent("|grpA|cube|cubeShape", "|grpB|cube", relative=True, shape=True)],
            tree("|grpB|cube", "|grpA|cube"),
        ),
        (
            "parent a dg node",
            [parent("cubeSet", "grpA", relative=True)],
            tree("grpA"),
        ),
        (
            "parent under a dg node",
            [parent("grpA", "cubeSet", relative=True)],
            tree("grpA"),
        ),
        (
            "parent under a shape",
            [parent("grpB", "|grpA|cube|cubeShape", relative=True)],
            tree("grpB"),
        ),
        (
            "parent a default camera",
            [parent("persp", "grpA", relative=True)],
            tree("persp", "grpA"),
        ),
        (
            "parent under a default camera",
            [parent("grpB", "persp", relative=True)],
            tree("persp", "grpB"),
        ),
        (
            "parent a locked node",
            [lock("grpB"), parent("grpB", "grpA", relative=True)],
            tree("grpB", "grpA"),
        ),
        (
            "parent under a locked node",
            [lock("grpB"), parent("ns:target", "grpB", relative=True)],
            tree("grpB", "ns:target"),
        ),
        (
            "parent out of a locked node",
            [lock("grpB"), parent("|grpB|cube", world=True, relative=True)],
            tree("grpB", "|cube"),
        ),
        (
            "parent keeping the place",
            [parent("ns:target", "grpB")],
            tree("ns:target", "grpB") + plug("ns:target.translate", "ns:target.rotate"),
        ),
        (
            "parent keeping the place under a moved group",
            [set_attr("grpB.translateX", 3), parent("ns:target", "grpB")],
            tree("ns:target", "grpB") + plug("ns:target.translate"),
        ),
        (
            "parent one argument",
            [parent("grpA", relative=True)],
            tree("grpA"),
        ),
        (
            "parent an instance",
            [parent("|grpA|cube", "grpB", relative=True, addObject=True)],
            tree("grpB"),
        ),
        (
            "parent under a new group",
            [
                create("transform", name="all"),
                parent("grpA", "grpB", "all", relative=True),
            ],
            tree("all", "grpA", "grpB", "|all|grpA|cube", "ns:target")
            + members("cubeSet"),
        ),
        (
            "parent then rename and delete",
            [
                parent("|grpA|cube", "ns:target", relative=True),
                ("rename", ["ns:target|cube", "moved"], {}),
                remove("grpB"),
            ],
            tree("moved", "ns:target", "grpA") + members("cubeSet"),
        ),
        (
            "parent back and forth",
            [
                parent("ns:target", "grpB", relative=True),
                parent("ns:target", world=True, relative=True),
            ],
            tree("ns:target", "grpB"),
        ),
        (
            "parent with a wildcard",
            [parent("grp*", "ns:target", relative=True)],
            tree("ns:target"),
        ),
        ("move", [("move", [1, 2, 3, "grpB"], {})], placed("grpB", "|grpB|cube")),
        (
            "move relative",
            [("move", [1, 2, 3, "grpB"], {"relative": True})],
            placed("grpB"),
        ),
        (
            "move a child",
            [set_attr("grpB.rotateY", 90), ("move", [1, 2, 3, "|grpB|cube"], {})],
            placed("|grpB|cube"),
        ),
        (
            "move a child relative",
            [
                set_attr("grpB.rotateY", 90),
                ("move", [1, 2, 3, "|grpB|cube"], {"relative": True}),
            ],
            placed("|grpB|cube"),
        ),
        (
            "move a child in object space",
            [
                set_attr("grpB.rotateY", 90),
                (
                    "move",
                    [1, 2, 3, "|grpB|cube"],
                    {"relative": True, "objectSpace": True},
                ),
            ],
            placed("|grpB|cube"),
        ),
        ("move one axis", [("move", [5, "grpB"], {"moveX": True})], placed("grpB")),
        ("move a driven node", [("move", [1, 2, 3, "grpA"], {})], placed("grpA")),
        ("rotate", [("rotate", [0, 45, 0, "grpB"], {})], placed("grpB", "|grpB|cube")),
        (
            "rotate relative",
            [
                set_attr("grpB.rotateY", 10),
                ("rotate", [0, 45, 0, "grpB"], {"relative": True}),
            ],
            placed("grpB"),
        ),
        ("scale", [("scale", [2, 2, 2, "grpB"], {})], placed("grpB", "|grpB|cube")),
        (
            "scale relative",
            [
                set_attr("grpB.scaleX", 3),
                ("scale", [2, 2, 2, "grpB"], {"relative": True}),
            ],
            placed("grpB"),
        ),
        (
            "xform translation",
            [("xform", ["grpB"], {"translation": [1, 2, 3]})],
            placed("grpB"),
        ),
        (
            "xform world translation of a child",
            [
                set_attr("grpB.rotateY", 90),
                (
                    "xform",
                    ["|grpB|cube"],
                    {"worldSpace": True, "translation": [1, 2, 3]},
                ),
            ],
            placed("|grpB|cube"),
        ),
        (
            "xform rotation",
            [("xform", ["grpB"], {"rotation": [10, 20, 30]})],
            placed("grpB"),
        ),
        (
            "xform world rotation of a child",
            [
                set_attr("grpB.rotateY", 90),
                (
                    "xform",
                    ["|grpB|cube"],
                    {"worldSpace": True, "rotation": [10, 20, 30]},
                ),
            ],
            placed("|grpB|cube"),
        ),
        ("xform scale", [("xform", ["grpB"], {"scale": [1, 2, 3]})], placed("grpB")),
        ("xform matrix", [("xform", ["grpB"], {"matrix": MATRIX})], placed("grpB")),
        (
            "xform world matrix of a child",
            [
                set_attr("grpB.translateX", 3),
                ("xform", ["|grpB|cube"], {"worldSpace": True, "matrix": MATRIX}),
            ],
            placed("|grpB|cube"),
        ),
        (
            "xform rotate order",
            [
                set_attr("grpB.rotate", 10, 20, 30),
                ("xform", ["grpB"], {"rotateOrder": "zxy"}),
            ],
            placed("grpB"),
        ),
        (
            "xform rotate order kept",
            [
                set_attr("grpB.rotate", 10, 20, 30),
                ("xform", ["grpB"], {"rotateOrder": "zxy", "preserve": True}),
            ],
            placed("grpB"),
        ),
        (
            "parent to the world keeping the place",
            [
                set_attr("grpB.translateX", 3),
                set_attr("grpB.rotateY", 90),
                parent("|grpB|cube", world=True),
            ],
            placed("|cube"),
        ),
    ],
}


def pivots(*names):
    """The pivots of transforms, with where they are."""
    calls = []
    for name in names:
        for attribute in (
            "rotatePivot",
            "scalePivot",
            "rotatePivotTranslate",
            "scalePivotTranslate",
            "translate",
            "shear",
        ):
            calls.append(("getAttr", [name + "." + attribute], {}))
        calls.append(("xform", [name], {"query": True, "pivots": True}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "pivots": True})
        )
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "matrix": True})
        )
    return calls


def grouped(*names):
    """Where nodes are once grouped, and what is selected."""
    calls = [
        ("ls", list(names), {"long": True}),
        ("ls", [], {"selection": True, "long": True}),
    ]
    return calls + pivots(*names)


def layered(*layers):
    calls = [("ls", [], {"type": "displayLayer"})]
    for layer in layers:
        calls.append(("listConnections", [layer], {"connections": True, "plugs": True}))
        calls.append(("getAttr", [layer + ".identification"], {}))
        calls.append(("editDisplayLayerMembers", [layer], {"query": True}))
    calls.append(
        ("listConnections", ["layerManager"], {"connections": True, "plugs": True})
    )
    calls.append(("ls", [], {"selection": True}))
    return calls


def visible(*names):
    return [("getAttr", [name + ".visibility"], {}) for name in names]


TOPS = ["persp", "top", "front", "side", "pivoted", "order0", "root", "offset", "loose"]
CASES["transforms"] += [
    (
        "xform query absolute",
        [],
        [
            (
                "xform",
                ["pivoted"],
                {"query": True, "absolute": True, "translation": True},
            ),
            (
                "xform",
                ["pivoted"],
                {"query": True, "absolute": True, "worldSpace": True, "rotation": True},
            ),
            ("xform", ["kid"], {"query": True, "relative": True, "translation": True}),
        ],
    ),
    (
        "xform absolute translation",
        [("xform", ["pivoted"], {"absolute": True, "translation": [1, 2, 3]})],
        placed("pivoted"),
    ),
    (
        "xform relative translation",
        [("xform", ["pivoted"], {"relative": True, "translation": [1, 2, 3]})],
        placed("pivoted"),
    ),
    (
        "xform relative world translation of a child",
        [
            (
                "xform",
                ["kid"],
                {"relative": True, "worldSpace": True, "translation": [1, 2, 3]},
            )
        ],
        placed("kid"),
    ),
    (
        "xform relative rotation",
        [("xform", ["pivoted"], {"relative": True, "rotation": [0.1, 0.2, 0.3]})],
        placed("pivoted"),
    ),
    (
        "xform relative scale",
        [("xform", ["pivoted"], {"relative": True, "scale": [2, 3, 4]})],
        placed("pivoted"),
    ),
    (
        "xform relative rotate pivot",
        [("xform", ["pivoted"], {"relative": True, "rotatePivot": [1, 0, 0]})],
        pivots("pivoted"),
    ),
    (
        "xform pivots",
        [("xform", ["pivoted"], {"pivots": [1, 2, 3]})],
        pivots("pivoted"),
    ),
    (
        "xform world pivots",
        [("xform", ["kid"], {"worldSpace": True, "pivots": [1, 2, 3]})],
        pivots("kid"),
    ),
    (
        "xform rotate pivot",
        [("xform", ["pivoted"], {"rotatePivot": [1, 2, 3]})],
        pivots("pivoted"),
    ),
    (
        "xform scale pivot",
        [("xform", ["pivoted"], {"scalePivot": [1, 2, 3]})],
        pivots("pivoted"),
    ),
    (
        "xform world rotate pivot of a child",
        [("xform", ["kid"], {"worldSpace": True, "rotatePivot": [1, 2, 3]})],
        pivots("kid"),
    ),
    (
        "xform zero transform pivots",
        [("xform", ["pivoted"], {"zeroTransformPivots": True})],
        pivots("pivoted"),
    ),
    (
        "xform shear",
        [("xform", ["pivoted"], {"shear": [0.1, 0.2, 0.3]})],
        pivots("pivoted"),
    ),
    (
        "xform center pivots of a mesh",
        [("xform", ["box"], {"centerPivots": True})],
        pivots("box"),
    ),
    (
        "xform center pivots of a group",
        [("xform", ["kid"], {"centerPivots": True})],
        pivots("kid"),
    ),
    (
        "xform center pivots with pivots",
        [
            ("xform", ["kid"], {"rotatePivot": [1, 2, 3], "scalePivot": [-1, 0, 2]}),
            ("xform", ["kid"], {"centerPivots": True}),
        ],
        pivots("kid"),
    ),
    (
        "xform center pivots of an empty node",
        [("xform", ["order1"], {"centerPivots": True})],
        pivots("order1"),
    ),
    (
        "xform relative shear",
        [("xform", ["pivoted"], {"relative": True, "shear": [0.1, 0.2, 0.3]})],
        pivots("pivoted"),
    ),
    ("group empty", [("group", [], {"empty": True, "name": "grpE"})], grouped("grpE")),
    (
        "group empty under a parent",
        [("group", [], {"empty": True, "name": "grpP", "parent": "kid"})],
        grouped("grpP"),
    ),
    ("group empty with no name", [("group", [], {"empty": True})], grouped("group1")),
    ("group a child", [("group", ["kid"], {"name": "grpK"})], grouped("grpK", "kid")),
    (
        "group two nodes",
        [("group", ["kid", "pivoted"], {"name": "grpT"})],
        grouped("grpT", "kid", "pivoted"),
    ),
    (
        "group under the world",
        [("group", ["kid"], {"world": True, "name": "grpW"})],
        grouped("grpW", "kid"),
    ),
    (
        "group relative",
        [("group", ["kid"], {"relative": True, "name": "grpR"})],
        grouped("grpR", "kid"),
    ),
    (
        "group absolute",
        [("group", ["kid"], {"absolute": True, "name": "grpA"})],
        grouped("grpA", "kid"),
    ),
    (
        "group under a parent",
        [("group", ["kid"], {"parent": "loose", "name": "grpPa"})],
        grouped("grpPa", "kid"),
    ),
    (
        "group the selection",
        [("select", ["loose", "offset"], {}), ("group", [], {})],
        grouped("group1", "loose", "offset"),
    ),
    (
        "group a node with no shape",
        [("group", ["loose"], {"name": "grpL"})],
        grouped("grpL", "loose"),
    ),
    (
        "group a joint",
        [("group", ["elbow"], {"name": "grpJ"})],
        grouped("grpJ", "elbow"),
    ),
    (
        "space locator",
        [("spaceLocator", [], {"name": "loc"})],
        [("ls", [], {"selection": True}), ("listRelatives", ["loc"], {"shapes": True})]
        + pivots("loc"),
    ),
    (
        "space locator at a position",
        [("spaceLocator", [], {"name": "locp", "position": [1, 2, 3]})],
        [("getAttr", ["locpShape.localPosition"], {})] + pivots("locp"),
    ),
    (
        "space locator with no name",
        [("spaceLocator", [], {}), ("spaceLocator", [], {})],
        [("ls", [], {"selection": True}), ("ls", [], {"type": "locator"})],
    ),
    ("hide a node", [("hide", ["kid"], {})], visible("kid", "box", "boxShape")),
    (
        "hide the selection",
        [("select", ["kid", "loose"], {}), ("hide", [], {})],
        visible("kid", "loose"),
    ),
    ("hide a shape", [("hide", ["boxShape"], {})], visible("box", "boxShape")),
    ("hide all", [("hide", [], {"all": True})], visible(*TOPS)),
    (
        "show a hidden node",
        [("setAttr", ["kid.visibility", False], {}), ("showHidden", ["kid"], {})],
        visible("kid"),
    ),
    (
        "show hidden above",
        [
            ("setAttr", ["pivoted.visibility", False], {}),
            ("setAttr", ["kid.visibility", False], {}),
            ("showHidden", ["box"], {"above": True}),
        ],
        visible("pivoted", "kid", "box"),
    ),
    (
        "show all hidden",
        [
            ("setAttr", ["kid.visibility", False], {}),
            ("setAttr", ["boxShape.visibility", False], {}),
            ("showHidden", [], {"all": True}),
        ],
        visible("kid", "boxShape"),
    ),
    (
        "display layer empty",
        [("createDisplayLayer", [], {"name": "lay", "empty": True})],
        layered("lay"),
    ),
    (
        "display layer of a node",
        [("createDisplayLayer", ["kid"], {"name": "lay"})],
        layered("lay"),
    ),
    (
        "display layer not recursing",
        [("createDisplayLayer", ["kid"], {"name": "lay", "noRecurse": True})],
        layered("lay"),
    ),
    (
        "display layer numbered",
        [("createDisplayLayer", [], {"name": "lay", "empty": True, "number": 7})],
        layered("lay"),
    ),
    (
        "display layer of the selection",
        [("select", ["loose"], {}), ("createDisplayLayer", [], {"name": "lay"})],
        layered("lay"),
    ),
    (
        "display layer with no name",
        [
            ("createDisplayLayer", [], {"empty": True}),
            ("createDisplayLayer", [], {"empty": True}),
        ],
        layered("layer1", "layer2"),
    ),
    (
        "display layer members",
        [
            ("createDisplayLayer", [], {"name": "lay", "empty": True}),
            ("editDisplayLayerMembers", ["lay", "box"], {}),
        ],
        layered("lay"),
    ),
    (
        "display layer members not recursing",
        [
            ("createDisplayLayer", [], {"name": "lay", "empty": True}),
            ("editDisplayLayerMembers", ["lay", "kid"], {"noRecurse": True}),
        ],
        layered("lay"),
    ),
    (
        "display layer members back to the default",
        [
            ("createDisplayLayer", ["kid"], {"name": "lay"}),
            ("editDisplayLayerMembers", ["defaultLayer", "box"], {}),
        ],
        layered("lay", "defaultLayer"),
    ),
    (
        "display layer members moved",
        [
            ("createDisplayLayer", ["kid"], {"name": "lay"}),
            ("createDisplayLayer", [], {"name": "other", "empty": True}),
            ("editDisplayLayerMembers", ["other", "box"], {"noRecurse": True}),
        ],
        layered("lay", "other"),
    ),
]
CASES["transforms"] += [
    (
        "rotate a child in world space",
        [("rotate", [0.1, 0.2, 0.3, "kid"], {"worldSpace": True})],
        placed("kid"),
    ),
    (
        "rotate a child relative in world space",
        [("rotate", [0.1, 0.2, 0.3, "kid"], {"worldSpace": True, "relative": True})],
        placed("kid"),
    ),
    (
        "rotate a child in object space",
        [("rotate", [0.1, 0.2, 0.3, "kid"], {"objectSpace": True})],
        placed("kid"),
    ),
    (
        "rotate a child relative in object space",
        [("rotate", [0.1, 0.2, 0.3, "kid"], {"objectSpace": True, "relative": True})],
        placed("kid"),
    ),
    (
        "rotate a child absolute",
        [("rotate", [0.1, 0.2, 0.3, "kid"], {"absolute": True})],
        placed("kid"),
    ),
    (
        "rotate relative about a pivot",
        [("rotate", [0.1, 0.2, 0.3, "kid"], {"relative": True, "pivot": [1, 2, 3]})],
        placed("kid"),
    ),
    (
        "rotate relative in xyz order",
        [
            (
                "rotate",
                [0.1, 0.2, 0.3, "pivoted"],
                {"relative": True, "forceOrderXYZ": True},
            )
        ],
        placed("pivoted"),
    ),
    (
        "rotate one axis",
        [("rotate", [0.1, 0.2, 0.3, "pivoted"], {"rotateY": True})],
        placed("pivoted"),
    ),
    (
        "rotate keeping the children",
        [
            (
                "rotate",
                [0.1, 0.2, 0.3, "kid"],
                {"relative": True, "preserveChildPosition": True},
            )
        ],
        placed("kid", "box"),
    ),
    (
        "rotate a joint",
        [("rotate", [0.1, 0.2, 0.3, "elbow"], {"relative": True})],
        placed("elbow", "tip"),
    ),
    (
        "rotate a joint in world space",
        [("rotate", [0.1, 0.2, 0.3, "elbow"], {"worldSpace": True})],
        placed("elbow"),
    ),
    (
        "move a child in object space",
        [("move", [1, 2, 3, "kid"], {"objectSpace": True, "relative": True})],
        placed("kid"),
    ),
    (
        "move a child absolute in object space",
        [("move", [1, 2, 3, "kid"], {"objectSpace": True})],
        placed("kid"),
    ),
    (
        "move a child with world distances",
        [
            (
                "move",
                [1, 2, 3, "kid"],
                {"objectSpace": True, "relative": True, "worldSpaceDistance": True},
            )
        ],
        placed("kid"),
    ),
    (
        "move the rotate pivot to a point",
        [("move", [1, 2, 3, "pivoted"], {"rotatePivotRelative": True})],
        placed("pivoted"),
    ),
    (
        "move keeping the children",
        [("move", [1, 2, 3, "kid"], {"relative": True, "preserveChildPosition": True})],
        placed("kid", "box"),
    ),
    (
        "move a joint relative",
        [("move", [1, 2, 3, "elbow"], {"relative": True})],
        placed("elbow"),
    ),
    ("scale a child", [("scale", [2, 3, 4, "kid"], {})], placed("kid")),
    (
        "scale a child relative",
        [("scale", [2, 3, 4, "kid"], {"relative": True})],
        placed("kid"),
    ),
    (
        "scale a child in world space",
        [("scale", [2, 3, 4, "kid"], {"worldSpace": True})],
        placed("kid"),
    ),
    (
        "scale a child in object space",
        [("scale", [2, 3, 4, "kid"], {"objectSpace": True, "relative": True})],
        placed("kid"),
    ),
    (
        "scale about a pivot",
        [("scale", [2, 3, 4, "pivoted"], {"relative": True, "pivot": [1, 2, 3]})],
        placed("pivoted"),
    ),
    (
        "scale keeping the children",
        [
            (
                "scale",
                [2, 3, 4, "kid"],
                {"relative": True, "preserveChildPosition": True},
            )
        ],
        placed("kid", "box"),
    ),
    (
        "scale a joint",
        [("scale", [2, 3, 4, "elbow"], {"relative": True})],
        placed("elbow", "tip"),
    ),
]


def keys(*names):
    """The keys, tangents and values of curves, and how they are wired. A
    name is a curve or a plug a curve drives."""
    calls = [("ls", [], {"type": "animCurve"})]
    for name in names:
        for flag in ("timeChange", "floatChange", "valueChange", "breakdown"):
            calls.append(("keyframe", [name], {"query": True, flag: True}))
        calls.append(("keyframe", [name], {"query": True, "name": True}))
        for flag in (
            "inTangentType",
            "outTangentType",
            "ix",
            "iy",
            "ox",
            "oy",
            "lock",
            "weightLock",
            "weightedTangents",
        ):
            calls.append(("keyTangent", [name], {"query": True, flag: True}))
        for time in (0.0, 3.0, 6.5, 11.0, 17.25, 30.0):
            calls.append(
                (
                    "keyframe",
                    [name],
                    {"query": True, "eval": True, "time": (time, time)},
                )
            )
    return calls


def driven(*plugs):
    """What drives plugs and their values at a few times."""
    calls = []
    for name in plugs:
        calls.append(("listConnections", [name], {"source": True, "plugs": True}))
        calls.append(("getAttr", [name], {}))
        for time in (2.0, 9.5, 21.0):
            calls.append(("getAttr", [name], {"time": time}))
    return calls


CASES["curves"] = [
    (
        "key a new plug",
        [
            (
                "setKeyframe",
                ["spline"],
                {"attribute": "translateY", "time": 3, "value": 2.0},
            )
        ],
        keys("spline.translateY") + driven("spline.translateY"),
    ),
    (
        "key between keys",
        [("setKeyframe", ["spline.translateX"], {"time": 7, "value": 10.0})],
        keys("splineCurve"),
    ),
    (
        "key over a key",
        [("setKeyframe", ["spline.translateX"], {"time": 5, "value": -1.0})],
        keys("splineCurve"),
    ),
    (
        "key at the current time",
        [("setKeyframe", ["spline.translateX"], {})],
        keys("splineCurve"),
    ),
    (
        "key with tangent types",
        [
            (
                "setKeyframe",
                ["spline"],
                {
                    "attribute": "translateZ",
                    "time": 8,
                    "value": 4.0,
                    "inTangentType": "linear",
                    "outTangentType": "step",
                },
            ),
            (
                "setKeyframe",
                ["spline"],
                {"attribute": "translateZ", "time": 2, "value": 1.0},
            ),
        ],
        keys("spline.translateZ"),
    ),
    (
        "insert a key",
        [("setKeyframe", ["spline.translateX"], {"time": 7, "insert": True})],
        keys("splineCurve"),
    ),
    (
        "key a rotation",
        [
            (
                "setKeyframe",
                ["spline"],
                {"attribute": "rotateX", "time": 2, "value": 30.0},
            )
        ],
        keys("spline.rotateX") + driven("spline.rotateX"),
    ),
    (
        "key a visibility",
        [
            (
                "setKeyframe",
                ["spline"],
                {"attribute": "visibility", "time": 11, "value": 0},
            ),
            (
                "setKeyframe",
                ["spline"],
                {"attribute": "visibility", "time": 15, "value": 1},
            ),
        ],
        keys("spline.visibility") + driven("spline.visibility"),
    ),
    (
        "key a scale",
        [("setKeyframe", ["spline"], {"attribute": "scaleY", "time": 4, "value": 2.0})],
        keys("spline.scaleY"),
    ),
    (
        "key a locked plug",
        [
            ("setAttr", ["spline.translateY"], {"lock": True}),
            (
                "setKeyframe",
                ["spline"],
                {"attribute": "translateY", "time": 3, "value": 2.0},
            ),
        ],
        keys("spline.translateY"),
    ),
    (
        "cut a key",
        [("cutKey", ["splineCurve"], {"time": (5, 5), "clear": True})],
        keys("splineCurve"),
    ),
    (
        "cut a range",
        [("cutKey", ["spline.translateX"], {"time": (4, 15), "clear": True})],
        keys("splineCurve"),
    ),
    (
        "cut by index",
        [("cutKey", ["splineCurve"], {"index": (1, 2), "clear": True})],
        keys("splineCurve"),
    ),
    (
        "cut every key",
        [("cutKey", ["single.translateX"], {"clear": True})],
        [("objExists", ["singleCurve"], {})] + driven("single.translateX"),
    ),
    (
        "move a key",
        [
            (
                "keyframe",
                ["splineCurve"],
                {"edit": True, "time": (9, 9), "timeChange": 2, "relative": True},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "move a key to a time",
        [
            (
                "keyframe",
                ["splineCurve"],
                {"edit": True, "index": (2, 2), "timeChange": 12, "absolute": True},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "change values",
        [
            (
                "keyframe",
                ["splineCurve"],
                {"edit": True, "index": (1, 2), "valueChange": 1.5, "relative": True},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "set values",
        [
            (
                "keyframe",
                ["splineCurve"],
                {"edit": True, "time": (14, 20), "valueChange": 3.0, "absolute": True},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "change tangent types",
        [
            (
                "keyTangent",
                ["splineCurve"],
                {
                    "edit": True,
                    "time": (5, 5),
                    "inTangentType": "linear",
                    "outTangentType": "flat",
                },
            )
        ],
        keys("splineCurve"),
    ),
    (
        "change every tangent type",
        [
            (
                "keyTangent",
                ["spline.translateX"],
                {"edit": True, "outTangentType": "step"},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "set a tangent angle",
        [
            (
                "keyTangent",
                ["splineCurve"],
                {"edit": True, "index": (2, 2), "inAngle": 15.0},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "unlock a tangent",
        [
            (
                "keyTangent",
                ["splineCurve"],
                {"edit": True, "index": (3, 3), "lock": False},
            ),
            (
                "keyTangent",
                ["splineCurve"],
                {"edit": True, "index": (3, 3), "outAngle": -30.0},
            ),
        ],
        keys("splineCurve"),
    ),
    (
        "weight a curve",
        [("keyTangent", ["splineCurve"], {"edit": True, "weightedTangents": True})],
        keys("splineCurve"),
    ),
    (
        "unweight a curve",
        [
            (
                "keyTangent",
                ["weightedFixedCurve"],
                {"edit": True, "weightedTangents": False},
            )
        ],
        keys("weightedFixedCurve"),
    ),
    (
        "set a weight",
        [
            ("keyTangent", ["weightedFixedCurve"], {"edit": True, "weightLock": False}),
            (
                "keyTangent",
                ["weightedFixedCurve"],
                {"edit": True, "index": (2, 2), "outWeight": 3.0},
            ),
        ],
        keys("weightedFixedCurve"),
    ),
    (
        "set a driven key",
        [
            (
                "setDrivenKeyframe",
                ["driven.translateY"],
                {
                    "currentDriver": "driver.translateZ",
                    "driverValue": 0.0,
                    "value": 1.0,
                },
            ),
            (
                "setDrivenKeyframe",
                ["driven.translateY"],
                {
                    "currentDriver": "driver.translateZ",
                    "driverValue": 2.0,
                    "value": 5.0,
                },
            ),
        ],
        keys("driven.translateY") + driven("driven.translateY"),
    ),
    (
        "set a driven key from a rotation",
        [
            (
                "setDrivenKeyframe",
                ["driven.translateZ"],
                {"currentDriver": "driver.rotateX", "driverValue": 0.0, "value": 0.0},
            ),
            (
                "setDrivenKeyframe",
                ["driven.translateZ"],
                {"currentDriver": "driver.rotateX", "driverValue": 90.0, "value": 3.0},
            ),
        ],
        keys("driven.translateZ")
        + [
            (
                "listConnections",
                ["driver.rotateX"],
                {"destination": True, "plugs": True},
            )
        ],
    ),
    (
        "set infinity",
        [
            (
                "setInfinity",
                ["spline.translateX"],
                {"preInfinite": "cycle", "postInfinite": "linear"},
            )
        ],
        keys("splineCurve")
        + [
            ("setInfinity", ["spline.translateX"], {"query": True, "preInfinite": True})
        ],
    ),
    (
        "change the time",
        [("currentTime", [15], {})],
        [("currentTime", [], {"query": True})]
        + driven("spline.translateX", "driven.translateX"),
    ),
    (
        "change the time without update",
        [("currentTime", [16], {"update": False})],
        [("currentTime", [], {"query": True})] + driven("spline.translateX"),
    ),
    (
        "playback range",
        [
            (
                "playbackOptions",
                [],
                {
                    "minTime": 5,
                    "maxTime": 50,
                    "animationStartTime": 0,
                    "animationEndTime": 60,
                },
            )
        ],
        [
            ("playbackOptions", [], {"query": True, flag: True})
            for flag in (
                "minTime",
                "maxTime",
                "animationStartTime",
                "animationEndTime",
                "by",
                "playbackSpeed",
            )
        ],
    ),
]
SPACES = [
    ("namespaceInfo", [], {"listOnlyNamespaces": True, "recurse": True}),
    ("namespaceInfo", [], {"currentNamespace": True}),
    ("ls", [], {"long": True}),
]


def space(name, **flags):
    return ("namespace", [name] if name is not None else [], flags)


CASES["names"] += [
    (
        "add a namespace",
        [space(None, add="extra")],
        SPACES + [space(None, exists="extra"), space(None, exists=":extra")],
    ),
    (
        "add a namespace under one",
        [space(None, add="inner", parent="ns")],
        SPACES + [space(None, exists="ns:inner")],
    ),
    ("add a namespace twice", [space(None, add="ns")], SPACES),
    ("set the namespace", [space(None, add="work"), space(None, set="work")], SPACES),
    (
        "create in the current namespace",
        [
            space(None, add="work"),
            space(None, set="work"),
            create("transform", name="made"),
            create("transform"),
            ("spaceLocator", [], {"name": "marker"}),
            ("group", [], {"empty": True, "name": "holder"}),
            ("sets", [], {"empty": True, "name": "chosen"}),
        ],
        SPACES,
    ),
    (
        "rename in the current namespace",
        [space(None, set="ns"), ("rename", ["grpB", "renamed"], {})],
        SPACES,
    ),
    ("set an unknown namespace", [space(None, set="missing")], SPACES),
    ("set the root namespace", [space(None, set="ns"), space(None, set=":")], SPACES),
    ("rename a namespace", [space(None, rename=["ns", "spot"])], SPACES),
    ("remove a full namespace", [space(None, removeNamespace="ns")], SPACES),
    (
        "remove a namespace into the root",
        [space(None, removeNamespace="ns", mergeNamespaceWithRoot=True)],
        SPACES,
    ),
    (
        "remove a namespace into its parent",
        [
            space(None, add="inner", parent="ns"),
            space(None, moveNamespace=["ns", "ns:inner"]),
            space(None, removeNamespace="ns:inner", mergeNamespaceWithParent=True),
        ],
        SPACES,
    ),
    (
        "remove a namespace and its nodes",
        [space(None, removeNamespace="ns", deleteNamespaceContent=True)],
        SPACES,
    ),
    (
        "remove an empty namespace",
        [space(None, add="extra"), space(None, removeNamespace="extra")],
        SPACES,
    ),
    (
        "move a namespace's nodes",
        [space(None, add="other"), space(None, moveNamespace=["ns", "other"])],
        SPACES,
    ),
    (
        "move nodes into the root",
        [space(None, moveNamespace=["ns", ":"], force=True)],
        SPACES,
    ),
]
COPIES = [
    ("ls", [], {"dagObjects": True, "long": True}),
    ("ls", [], {"long": True}),
    ("ls", [], {"selection": True, "long": True}),
    ("sets", ["initialShadingGroup"], {"query": True}),
]


def copied(*names):
    """What a copy holds: its connections, values and children."""
    calls = list(COPIES)
    for name in names:
        calls.append(("listConnections", [name], {"connections": True, "plugs": True}))
        calls.append(("getAttr", [name + ".translate"], {}))
        calls.append(
            ("listRelatives", [name], {"allDescendents": True, "fullPath": True})
        )
        calls.append(("lockNode", [name], {"query": True, "lock": True}))
    return calls


ORDER = [
    ("ls", [], {"assemblies": True}),
    ("ls", [], {"dagObjects": True, "long": True}),
    ("ls", [], {}),
    ("listRelatives", ["grpA"], {"children": True}),
]
CASES["names"] += [
    ("reorder to the front", [("reorder", ["grpB"], {"front": True})], ORDER),
    ("reorder to the back", [("reorder", ["grpA"], {"back": True})], ORDER),
    (
        "reorder a child",
        [("reorder", ["grpA_parentConstraint1"], {"front": True})],
        ORDER,
    ),
    ("reorder forward", [("reorder", ["grpA"], {"relative": 1})], ORDER),
    ("reorder backward", [("reorder", ["ns:target"], {"relative": (-2)})], ORDER),
    ("reorder past the end", [("reorder", ["grpA"], {"relative": 10})], ORDER),
    ("reorder two nodes", [("reorder", ["grpB", "ns:target"], {"front": True})], ORDER),
]
CASES["points"] = [
    (
        "duplicate a group",
        [("duplicate", ["cubes"], {})],
        copied("cubes1", "|cubes1|inA", "|cubes1|inA|inAShape")
        + [("pointPosition", ["|cubes1|inA|inAShape.vtx[3]"], {})],
    ),
    (
        "duplicate with a name",
        [("duplicate", ["cubes"], {"name": "copied"})],
        copied("copied"),
    ),
    (
        "duplicate the roots only",
        [("duplicate", ["cubes"], {"returnRootsOnly": True})],
        copied("cubes1"),
    ),
    (
        "duplicate renaming children",
        [("duplicate", ["cubes"], {"renameChildren": True})],
        copied("cubes1"),
    ),
    (
        "duplicate the parent only",
        [("duplicate", ["cubes"], {"parentOnly": True})],
        copied("cubes1"),
    ),
    ("duplicate a child", [("duplicate", ["|cubes|inA"], {})], copied("|cubes|inA1")),
    (
        "duplicate a tweaked mesh",
        [("duplicate", ["tweaked"], {})],
        copied("tweaked1") + [("pointPosition", ["tweaked1.vtx[1]"], {})],
    ),
    (
        "duplicate a curve",
        [("duplicate", ["wavy"], {})],
        copied("wavy1") + [("pointPosition", ["wavy1.cv[1]"], {})],
    ),
    (
        "duplicate two nodes",
        [("duplicate", ["solo", "hidden"], {})],
        copied("solo1", "hidden1"),
    ),
    (
        "duplicate a locked node",
        [("lockNode", ["plainCube"], {"lock": True}), ("duplicate", ["plainCube"], {})],
        copied("plainCube1"),
    ),
    (
        "duplicate a shape",
        [("duplicate", ["|plainCube|plainCubeShape"], {})],
        copied("plainCube1"),
    ),
    (
        "duplicate a mesh with history",
        [("duplicate", ["history"], {})],
        copied("history1"),
    ),
    (
        "duplicate with input connections",
        [("duplicate", ["skinRoot"], {"inputConnections": True})],
        copied("skinRoot1"),
    ),
]
CASES["points"] += [
    (
        "delete the history of a mesh with none",
        [("delete", ["plainCube"], {"constructionHistory": True})],
        COPIES + [("listHistory", ["plainCube"], {})],
    ),
    (
        "delete the history of a mesh",
        [("delete", ["history"], {"constructionHistory": True})],
        COPIES + [("listHistory", ["history"], {})],
    ),
]


def frozen(*names):
    """The values and points of transforms and the curves under them."""
    calls = list(COPIES)
    for name in names:
        for attribute in (
            "translate",
            "rotate",
            "scale",
            "shear",
            "rotatePivot",
            "scalePivot",
            "rotatePivotTranslate",
            "scalePivotTranslate",
        ):
            calls.append(("getAttr", [name + "." + attribute], {}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "pivots": True})
        )
    return calls


CURVE_POINTS = [("pointPosition", ["wavy.cv[%d]" % index], {}) for index in range(4)]
CASES["points"] += [
    (
        "make a curve",
        [
            (
                "curve",
                [],
                {"degree": 3, "point": [(0, 0, 0), (1, 2, 0), (3, 2, 1), (4, 0, 0)]},
            )
        ],
        COPIES
        + [("pointPosition", ["curve1.cv[2]"], {}), ("ls", [], {"selection": True})],
    ),
    (
        "make a named linear curve",
        [
            (
                "curve",
                [],
                {
                    "degree": 1,
                    "point": [(0, 0, 0), (1, 1, 0), (2, 0, 0)],
                    "name": "line",
                },
            )
        ],
        COPIES
        + [
            ("pointPosition", ["line.cv[1]"], {}),
            ("listRelatives", ["line"], {"shapes": True}),
        ],
    ),
    (
        "make a curve with knots",
        [
            (
                "curve",
                [],
                {
                    "degree": 2,
                    "point": [(0, 0, 0), (1, 1, 0), (2, 0, 0), (3, 1, 0)],
                    "knot": [0, 0, 1, 2, 2],
                },
            )
        ],
        COPIES
        + [("getAttr", ["curve1.spans"], {}), ("pointPosition", ["curve1.cv[3]"], {})],
    ),
    (
        "freeze a curve",
        [
            ("setAttr", ["wavy.translate", 1, 2, 3], {}),
            ("setAttr", ["wavy.rotate", 10, 20, 30], {}),
            ("setAttr", ["wavy.scale", 2, 1, 0.5], {}),
            (
                "makeIdentity",
                ["wavy"],
                {"apply": True, "translate": True, "rotate": True, "scale": True},
            ),
        ],
        frozen("wavy") + CURVE_POINTS,
    ),
    (
        "freeze the translation of a curve",
        [
            ("setAttr", ["wavy.translate", 1, 2, 3], {}),
            ("setAttr", ["wavy.rotate", 10, 20, 30], {}),
            ("makeIdentity", ["wavy"], {"apply": True, "translate": True}),
        ],
        frozen("wavy") + CURVE_POINTS,
    ),
    (
        "freeze a curve with pivots",
        [
            ("setAttr", ["wavy.rotatePivot", 1, 1, 0], {}),
            ("setAttr", ["wavy.rotate", 0, 0, 45], {}),
            ("makeIdentity", ["wavy"], {"apply": True, "rotate": True}),
        ],
        frozen("wavy") + CURVE_POINTS,
    ),
    (
        "reset a curve",
        [("setAttr", ["wavy.translate", 1, 2, 3], {}), ("makeIdentity", ["wavy"], {})],
        frozen("wavy") + CURVE_POINTS,
    ),
    (
        "freeze a group",
        [
            ("setAttr", ["cubes.translate", 1, 0, 0], {}),
            ("makeIdentity", ["cubes"], {"apply": True, "translate": True}),
        ],
        frozen("cubes", "|cubes|inA") + [("pointPosition", ["inAShape.vtx[0]"], {})],
    ),
]


def jointed(*names):
    calls = [
        ("ls", [], {"type": "joint", "long": True}),
        ("ls", [], {"selection": True}),
    ]
    for name in names:
        for attribute in ("translate", "jointOrient", "radius", "rotate"):
            calls.append(("getAttr", [name + "." + attribute], {}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "translation": True})
        )
        calls.append(("listConnections", [name], {"connections": True, "plugs": True}))
    return calls


CASES["rig"] = [
    (
        "make a joint",
        [("select", [], {"clear": True}), ("joint", [], {"position": (1, 2, 3)})],
        jointed("joint1"),
    ),
    (
        "make a chain",
        [
            ("select", [], {"clear": True}),
            ("joint", [], {"name": "root", "position": (0, 0, 0)}),
            ("joint", [], {"name": "middle", "position": (0, 5, 0)}),
            ("joint", [], {"name": "end", "position": (2, 8, 0), "radius": 0.5}),
        ],
        jointed("root", "middle", "end"),
    ),
    (
        "make a joint under the selection",
        [
            ("select", ["knee"], {}),
            ("joint", [], {"name": "toe", "position": (0, -1, 2)}),
        ],
        jointed("toe"),
    ),
    (
        "make a joint relative",
        [
            ("select", ["knee"], {}),
            ("joint", [], {"name": "toe", "position": (1, 0, 0), "relative": True}),
        ],
        jointed("toe"),
    ),
    (
        "make a joint with an orientation",
        [
            ("select", [], {"clear": True}),
            (
                "joint",
                [],
                {"name": "turned", "position": (1, 0, 0), "orientation": (10, 20, 30)},
            ),
        ],
        jointed("turned"),
    ),
    (
        "edit a joint radius",
        [("joint", ["knee"], {"edit": True, "radius": 2.5})],
        jointed("knee"),
    ),
]


def skinned(skin, mesh, *vertices):
    """What a skin weights, by vertex, and its influences."""
    calls = [
        ("skinCluster", [skin], {"query": True, "influence": True}),
        ("skinCluster", [skin], {"query": True, "weightedInfluence": True}),
        ("getAttr", [skin + ".weightList"], {"multiIndices": True}),
    ]
    for vertex in vertices:
        component = "%s.vtx[%d]" % (mesh, vertex)
        calls.append(("skinPercent", [skin, component], {"query": True, "value": True}))
        calls.append(("getAttr", ["%s.weightList[%d].weights" % (skin, vertex)], {}))
        calls.append(
            (
                "getAttr",
                ["%s.weightList[%d].weights" % (skin, vertex)],
                {"multiIndices": True},
            )
        )
    return calls


BODY = skinned("bodySkin", "body", 0, 1, 2, 25, 50, 99)
INFLUENCES = [
    ("getAttr", ["bindPose1.members"], {"multiIndices": True}),
    ("listConnections", ["bindPose1"], {"connections": True, "plugs": True}),
]
for _multi in (
    "matrix",
    "bindPreMatrix",
    "dropoff",
    "lockWeights",
    "influenceColor",
    "paintTrans",
    "smoothness",
    "nurbsSamples",
):
    INFLUENCES.append(("getAttr", ["bodySkin." + _multi], {"multiIndices": True}))

for _index in range(4):
    INFLUENCES.append(("getAttr", ["bodySkin.bindPreMatrix[%d]" % _index], {}))
    INFLUENCES.append(("getAttr", ["bodySkin.dropoff[%d]" % _index], {}))
    INFLUENCES.append(("getAttr", ["bindPose1.xformMatrix[%d]" % _index], {}))
    INFLUENCES.append(("getAttr", ["bindPose1.worldMatrix[%d]" % _index], {}))


def wired(node, *more):
    """The connections of nodes, and what is under the first."""
    calls = [("listRelatives", [node], {"children": True, "fullPath": True})]
    for name in (node,) + more:
        calls.append(("listConnections", [name], {"connections": True, "plugs": True}))
    return calls


def constrained(node, constraint, kind):
    calls = wired(node, constraint)
    for attribute in ("translate", "rotate", "scale"):
        calls.append(("getAttr", [node + "." + attribute], {}))
    calls.append(("xform", [node], {"query": True, "worldSpace": True, "matrix": True}))
    calls.append((kind, [constraint], {"query": True, "targetList": True}))
    calls.append((kind, [constraint], {"query": True, "weightAliasList": True}))
    calls.append(("listAttr", [constraint], {"userDefined": True}))
    for attribute in (
        "target",
        "restTranslate",
        "restRotate",
        "offset",
        "aimVector",
        "upVector",
        "worldUpType",
        "interpType",
    ):
        calls.append(("getAttr", [constraint + "." + attribute], {}))
    calls.append(("getAttr", [constraint + ".target"], {"multiIndices": True}))
    return calls


def driven(name, translate=(4, 0, 0), rotate=(0, 0, 0)):
    return [
        ("select", [], {"clear": True}),
        ("createNode", ["transform"], {"name": name}),
        ("setAttr", [name + ".translate"] + list(translate), {}),
        ("setAttr", [name + ".rotate"] + list(rotate), {}),
    ]


def shaped(base, deformer):
    calls = [
        ("blendShape", [deformer], {"query": True, "target": True}),
        ("blendShape", [deformer], {"query": True, "weight": True}),
        ("blendShape", [deformer], {"query": True, "geometry": True}),
        ("aliasAttr", [deformer], {"query": True}),
        ("listHistory", [base], {}),
        ("ls", [], {"intermediateObjects": True}),
        ("listRelatives", [base], {"shapes": True}),
        ("getAttr", [deformer + ".weight"], {"multiIndices": True}),
        ("getAttr", [deformer + ".origin"], {}),
        ("getAttr", [deformer + ".topologyCheck"], {}),
    ]
    return calls + wired(base, deformer)


def chained(*names):
    calls = jointed(*names)
    calls.append(("ls", [], {"type": ["ikHandle", "ikEffector"]}))
    return calls


CAMERA_FLAGS = (
    "focalLength",
    "filmFit",
    "overscan",
    "horizontalFilmOffset",
    "verticalFilmOffset",
    "lockTransform",
    "cameraScale",
    "horizontalFilmAperture",
    "verticalFilmAperture",
    "nearClipPlane",
    "farClipPlane",
    "orthographic",
)


def filmed(camera):
    calls = [
        ("ls", [], {"cameras": True}),
        ("listRelatives", [camera], {"shapes": True}),
    ]
    for flag in CAMERA_FLAGS:
        calls.append(("camera", [camera], {"query": True, flag: True}))
    return calls


LIMITED = []
for _flag in (
    "translationX",
    "translationZ",
    "rotationX",
    "scaleY",
    "enableTranslationX",
    "enableTranslationZ",
    "enableRotationX",
    "enableScaleY",
):
    LIMITED.append(("transformLimits", ["limited"], {"query": True, _flag: True}))

LIMITED += [("getAttr", ["limited.translate"], {}), ("getAttr", ["limited.scale"], {})]
BAG = [
    ("sets", ["bag"], {"query": True}),
    ("sets", ["bag"], {"query": True, "size": True}),
    ("sets", ["leader"], {"isMember": "bag"}),
    ("sets", ["pointed"], {"isMember": "bag"}),
    ("sets", ["initialShadingGroup"], {"query": True, "nodesOnly": True}),
]
CASES["rig"] += [
    (
        "set a skin weight",
        [
            (
                "skinPercent",
                ["bodySkin", "body.vtx[1]"],
                {"transformValue": [("hip", 0.5)]},
            )
        ],
        BODY,
    ),
    (
        "set two skin weights",
        [
            (
                "skinPercent",
                ["bodySkin", "body.vtx[50]"],
                {"transformValue": [("hip", 0.2), ("ankle", 0.3)]},
            )
        ],
        BODY,
    ),
    (
        "set a skin weight with a locked one",
        [
            ("setAttr", ["knee.lockInfluenceWeights", 1], {}),
            (
                "skinPercent",
                ["bodySkin", "body.vtx[25]"],
                {"transformValue": [("hip", 0.9)]},
            ),
        ],
        BODY,
    ),
    (
        "set a skin weight zeroing the rest",
        [
            (
                "skinPercent",
                ["bodySkin", "body.vtx[50]"],
                {"transformValue": [("ankle", 0.6)], "zeroRemainingInfluences": True},
            )
        ],
        BODY,
    ),
    (
        "set a skin weight relative",
        [
            (
                "skinPercent",
                ["bodySkin", "body.vtx[1]"],
                {"transformValue": [("hip", 0.1)], "relative": True},
            )
        ],
        BODY,
    ),
    (
        "set skin weights on several vertices",
        [
            (
                "skinPercent",
                ["bodySkin", "body.vtx[0:2]"],
                {"transformValue": [("knee", 1.0)]},
            )
        ],
        BODY,
    ),
    (
        "normalize skin weights",
        [
            ("setAttr", ["bodySkin.normalizeWeights", 0], {}),
            (
                "skinPercent",
                ["bodySkin", "body.vtx[1]"],
                {"transformValue": [("hip", 0.9)]},
            ),
            ("setAttr", ["bodySkin.normalizeWeights", 1], {}),
            ("skinPercent", ["bodySkin", "body.vtx[1]"], {"normalize": True}),
        ],
        BODY,
    ),
    (
        "prune skin weights",
        [("skinPercent", ["bodySkin", "body"], {"pruneWeights": 0.3})],
        BODY,
    ),
    (
        "add a skin influence",
        [
            ("select", [], {"clear": True}),
            ("joint", [], {"name": "extra", "position": (2, 5, 0)}),
            (
                "skinCluster",
                ["bodySkin"],
                {"edit": True, "addInfluence": "extra", "weight": 0},
            ),
            ("getAttr", ["bodySkin.bindPreMatrix[3]"], {}),
            ("getAttr", ["bodySkin.lockWeights"], {"multiIndices": True}),
        ],
        INFLUENCES + BODY + wired("bodySkin", "extra"),
    ),
    (
        "add a locked skin influence",
        [
            ("select", [], {"clear": True}),
            ("joint", [], {"name": "extra", "position": (2, 5, 0)}),
            (
                "skinCluster",
                ["bodySkin"],
                {
                    "edit": True,
                    "addInfluence": "extra",
                    "weight": 0,
                    "lockWeights": True,
                },
            ),
        ],
        INFLUENCES
        + BODY
        + wired("bodySkin", "extra")
        + [("getAttr", ["extra.liw"], {})],
    ),
    (
        "remove a skin influence",
        [("skinCluster", ["bodySkin"], {"edit": True, "removeInfluence": "ankle"})],
        INFLUENCES[1:] + BODY + wired("bodySkin"),
    ),
    (
        "force normalized skin weights",
        [
            ("setAttr", ["bodySkin.normalizeWeights", 0], {}),
            (
                "skinPercent",
                ["bodySkin", "body.vtx[1]"],
                {"transformValue": [("hip", 0.9)]},
            ),
            (
                "skinCluster",
                ["bodySkin"],
                {"edit": True, "forceNormalizeWeights": True},
            ),
        ],
        BODY,
    ),
    (
        "bind to one joint",
        [
            (
                "skinCluster",
                ["hip", "bump"],
                {"toSelectedBones": True, "name": "bumpSkin"},
            )
        ],
        skinned("bumpSkin", "bump", 0, 10, 300)
        + wired("bump", "bumpSkin")
        + [("listHistory", ["bump"], {}), ("ls", [], {"intermediateObjects": True})],
    ),
    (
        "bind to two joints",
        [
            (
                "skinCluster",
                ["hip", "knee", "bump"],
                {"toSelectedBones": True, "name": "bumpSkin"},
            )
        ],
        skinned("bumpSkin", "bump", 0, 10, 300),
    ),
    (
        "parent constrain",
        driven("driven") + [("parentConstraint", ["leader", "driven"], {})],
        constrained("driven", "driven_parentConstraint1", "parentConstraint"),
    ),
    (
        "parent constrain with an offset",
        driven("driven", rotate=(0, 30, 0))
        + [
            (
                "parentConstraint",
                ["leader", "driven"],
                {"maintainOffset": True, "name": "held"},
            )
        ],
        constrained("driven", "held", "parentConstraint"),
    ),
    (
        "parent constrain to two targets",
        driven("driven")
        + [("parentConstraint", ["leader", "other", "driven"], {"weight": 0.5})],
        constrained("driven", "driven_parentConstraint1", "parentConstraint"),
    ),
    (
        "parent constrain skipping axes",
        driven("driven")
        + [
            (
                "parentConstraint",
                ["leader", "driven"],
                {"skipTranslate": ["y"], "skipRotate": "x"},
            )
        ],
        constrained("driven", "driven_parentConstraint1", "parentConstraint"),
    ),
    (
        "point constrain",
        driven("driven") + [("pointConstraint", ["leader", "driven"], {})],
        constrained("driven", "driven_pointConstraint1", "pointConstraint"),
    ),
    (
        "point constrain with an offset",
        driven("driven")
        + [
            (
                "pointConstraint",
                ["leader", "other", "driven"],
                {"offset": (1, 0, 0), "skip": "y"},
            )
        ],
        constrained("driven", "driven_pointConstraint1", "pointConstraint"),
    ),
    (
        "orient constrain",
        driven("driven", rotate=(0, 0, 45))
        + [
            ("setAttr", ["leader.rotate", 10, 20, 30], {}),
            ("orientConstraint", ["leader", "driven"], {"maintainOffset": True}),
        ],
        constrained("driven", "driven_orientConstraint1", "orientConstraint"),
    ),
    (
        "aim constrain",
        driven("driven")
        + [
            (
                "aimConstraint",
                ["leader", "driven"],
                {
                    "aimVector": (1, 0, 0),
                    "upVector": (0, 1, 0),
                    "worldUpType": "vector",
                    "worldUpVector": (0, 1, 0),
                },
            )
        ],
        constrained("driven", "driven_aimConstraint1", "aimConstraint"),
    ),
    (
        "aim constrain to an object up",
        driven("driven")
        + [
            (
                "aimConstraint",
                ["leader", "driven"],
                {
                    "aimVector": (0, 0, 1),
                    "upVector": (0, 1, 0),
                    "worldUpType": "object",
                    "worldUpObject": "other",
                },
            )
        ],
        constrained("driven", "driven_aimConstraint1", "aimConstraint"),
    ),
    (
        "scale constrain",
        driven("driven")
        + [
            ("setAttr", ["other.scale", 2, 3, 4], {}),
            ("scaleConstraint", ["other", "driven"], {}),
        ],
        constrained("driven", "driven_scaleConstraint1", "scaleConstraint"),
    ),
    (
        "edit a constraint weight",
        [("parentConstraint", ["leader", "follower"], {"edit": True, "weight": 0.25})],
        constrained("follower", "followParent", "parentConstraint"),
    ),
    (
        "remove a constraint target",
        [("parentConstraint", ["other", "follower"], {"edit": True, "remove": True})],
        constrained("follower", "followParent", "parentConstraint"),
    ),
    (
        "make a blend shape",
        [("blendShape", ["blob", "bump"], {"name": "bumpShapes"})],
        shaped("bump", "bumpShapes"),
    ),
    (
        "make a blend shape with options",
        [
            (
                "blendShape",
                ["blob", "bump"],
                {
                    "name": "bumpShapes",
                    "origin": "local",
                    "topologyCheck": False,
                    "frontOfChain": True,
                },
            )
        ],
        shaped("bump", "bumpShapes"),
    ),
    (
        "set a blend shape weight",
        [("blendShape", ["blobShapes"], {"edit": True, "weight": [(0, 0.8)]})],
        shaped("blob", "blobShapes"),
    ),
    (
        "add a blend shape target",
        [
            ("duplicate", ["bump"], {"name": "bump2"}),
            (
                "blendShape",
                ["blobShapes"],
                {"edit": True, "target": ("blob", 1, "bump2", 1.0)},
            ),
        ],
        shaped("blob", "blobShapes"),
    ),
    ("make a camera", [("camera", [], {})], filmed("camera1")),
    (
        "make a named camera",
        [("camera", [], {"name": "newCam", "focalLength": 35})],
        filmed("newCam"),
    ),
    (
        "edit a camera",
        [
            (
                "camera",
                ["shotCamShape"],
                {
                    "edit": True,
                    "focalLength": 85,
                    "filmFit": "vertical",
                    "overscan": 1.2,
                    "horizontalFilmOffset": 0.1,
                    "lockTransform": True,
                    "cameraScale": 2,
                },
            )
        ],
        filmed("shotCam"),
    ),
    (
        "limit a translation",
        [
            (
                "transformLimits",
                ["limited"],
                {"translationZ": (-3, 3), "enableTranslationZ": (True, False)},
            )
        ],
        LIMITED,
    ),
    (
        "limit past the value",
        [("transformLimits", ["limited"], {"translationX": (1, 5)})],
        LIMITED,
    ),
    (
        "limit a rotation and a scale",
        [
            (
                "transformLimits",
                ["limited"],
                {
                    "rotationX": (-10, 10),
                    "enableRotationX": (1, 1),
                    "scaleY": (0.5, 2),
                    "enableScaleY": (1, 1),
                },
            )
        ],
        LIMITED,
    ),
    (
        "make an IK handle",
        [
            ("select", [], {"clear": True}),
            ("joint", [], {"name": "a", "position": (5, 0, 0)}),
            ("joint", [], {"name": "b", "position": (5, 4, 1)}),
            ("joint", [], {"name": "c", "position": (5, 8, 0)}),
            (
                "ikHandle",
                [],
                {
                    "startJoint": "a",
                    "endEffector": "c",
                    "name": "newIk",
                    "solver": "ikRPsolver",
                },
            ),
        ],
        chained("a", "b", "c")
        + wired("newIk", "effector2")
        + [
            ("getAttr", ["newIk.translate"], {}),
            ("getAttr", ["newIk.poleVector"], {}),
            ("ikHandle", ["newIk"], {"query": True, "jointList": True}),
        ],
    ),
    (
        "make an SC IK handle",
        [
            ("select", [], {"clear": True}),
            ("joint", [], {"name": "a", "position": (5, 0, 0)}),
            ("joint", [], {"name": "b", "position": (5, 4, 1)}),
            (
                "ikHandle",
                [],
                {"startJoint": "a", "endEffector": "b", "solver": "ikSCsolver"},
            ),
        ],
        chained("a", "b") + wired("ikHandle2", "effector2"),
    ),
    (
        "list intermediate objects",
        [],
        [
            ("ls", [], {"intermediateObjects": True}),
            ("ls", [], {"type": "mesh", "intermediateObjects": True, "long": True}),
            ("ls", [], {"type": "mesh", "noIntermediate": True}),
        ],
    ),
    (
        "remove a multi element",
        [("removeMultiInstance", ["bodySkin.weightList[2]"], {})],
        BODY,
    ),
    (
        "remove a connected multi element",
        [("removeMultiInstance", ["followParent.target[1]"], {"break": True})],
        constrained("follower", "followParent", "parentConstraint"),
    ),
    (
        "remove a connected element and keep it",
        [("removeMultiInstance", ["followParent.target[1]"], {"break": False})],
        constrained("follower", "followParent", "parentConstraint"),
    ),
    (
        "include in a set",
        [
            ("sets", [], {"name": "bag", "empty": True}),
            ("sets", ["leader", "other"], {"include": "bag"}),
        ],
        BAG,
    ),
    (
        "clear a set",
        [
            ("sets", ["leader", "other"], {"name": "bag"}),
            ("sets", [], {"clear": "bag"}),
        ],
        BAG,
    ),
]
SETS = [
    ("polyColorSet", ["plainCube"], {"query": True, "allColorSets": True}),
    ("polyColorSet", ["plainCube"], {"query": True, "currentColorSet": True}),
    ("polyUVSet", ["plainCube"], {"query": True, "allUVSets": True}),
    ("polyUVSet", ["plainCube"], {"query": True, "currentUVSet": True}),
    ("polyEvaluate", ["plainCube"], {"uvcoord": True}),
    ("getAttr", ["plainCube.uvSet"], {"multiIndices": True}),
    ("getAttr", ["plainCube.colorSet"], {"multiIndices": True}),
]
KEPT_SETS = [call for call in SETS if not call[2].get("multiIndices")]
CASES["points"] += [
    (
        "create a colour set",
        [("polyColorSet", ["plainCube"], {"create": True, "colorSet": "extra"})],
        SETS,
    ),
    (
        "rename a colour set",
        [
            (
                "polyColorSet",
                ["plainCube"],
                {"rename": True, "colorSet": "paint", "newColorSet": "paint2"},
            )
        ],
        SETS,
    ),
    (
        "delete a colour set",
        [("polyColorSet", ["plainCube"], {"delete": True, "colorSet": "paint"})],
        KEPT_SETS,
    ),
    (
        "set the current colour set",
        [
            (
                "polyColorSet",
                ["plainCube"],
                {"currentColorSet": True, "colorSet": "paint"},
            )
        ],
        SETS,
    ),
    (
        "copy a colour set",
        [
            (
                "polyColorSet",
                ["plainCube"],
                {"copy": True, "colorSet": "paint", "newColorSet": "copied"},
            )
        ],
        SETS,
    ),
    (
        "create a UV set",
        [("polyUVSet", ["plainCube"], {"create": True, "uvSet": "third"})],
        SETS,
    ),
    (
        "rename a UV set",
        [
            (
                "polyUVSet",
                ["plainCube"],
                {"rename": True, "uvSet": "second", "newUVSet": "renamed"},
            )
        ],
        SETS,
    ),
    (
        "delete a UV set",
        [("polyUVSet", ["plainCube"], {"delete": True, "uvSet": "second"})],
        KEPT_SETS,
    ),
    (
        "delete a UV set holding UVs",
        [
            (
                "polyUVSet",
                ["plainCube"],
                {"copy": True, "uvSet": "map1", "newUVSet": "copied"},
            ),
            ("polyUVSet", ["plainCube"], {"delete": True, "uvSet": "copied"}),
        ],
        KEPT_SETS
        + [("polyEvaluate", ["plainCube"], {"uvcoord": True, "uvSetName": "map1"})],
    ),
    (
        "delete the default UV set",
        [("polyUVSet", ["plainCube"], {"delete": True, "uvSet": "map1"})],
        SETS,
    ),
    (
        "set the current UV set",
        [("polyUVSet", ["plainCube"], {"currentUVSet": True, "uvSet": "second"})],
        SETS,
    ),
    (
        "copy a UV set",
        [
            (
                "polyUVSet",
                ["plainCube"],
                {"copy": True, "uvSet": "map1", "newUVSet": "copied"},
            )
        ],
        SETS,
    ),
    (
        "create a colour set on a skinned mesh",
        [("polyColorSet", ["skinned"], {"create": True, "colorSet": "extra"})],
        [
            ("polyColorSet", ["skinned"], {"query": True, "allColorSets": True}),
            ("listHistory", ["skinned"], {}),
        ],
    ),
]


def staged():
    """Targets and a driven node placed with rotations, scales, pivots and
    turned parents, for the values constraints give."""
    calls = [("select", [], {"clear": True})]
    for name, parent, values in (
        ("holder", None, {"t": (0, 1, 0), "r": (20, 0, 10), "s": (1, 2, 1)}),
        (
            "goal",
            "holder",
            {
                "t": (1, 2, 3),
                "r": (30, 40, 50),
                "s": (1.5, 1, 0.5),
                "rp": (0.2, 0.1, 0),
                "ro": 2,
            },
        ),
        ("second", None, {"t": (-3, 2, 1), "r": (0, -60, 15), "s": (2, 2, 2)}),
        ("base", None, {"t": (2, 0, 0), "r": (0, 45, 0), "s": (2, 2, 2)}),
        ("moved", "base", {"t": (1, 1, 1), "r": (10, 0, 0), "rp": (0, 0.5, 0)}),
    ):
        flags = {"name": name}
        if parent:
            flags["parent"] = parent
        calls.append(("createNode", ["transform"], flags))
        for attribute, value in sorted(values.items()):
            if isinstance(value, tuple):
                calls.append(("setAttr", [name + "." + attribute] + list(value), {}))
            else:
                calls.append(("setAttr", [name + "." + attribute, value], {}))
    return calls


def placed(constraint, kind):
    calls = constrained("moved", constraint, kind) + [
        ("xform", ["moved"], {"query": True, "worldSpace": True, "rotatePivot": True})
    ]
    for index in (0, 1):
        for attribute in ("targetOffsetTranslate", "targetOffsetRotate"):
            plug = "%s.target[%d].%s" % (constraint, index, attribute)
            calls.append(("getAttr", [plug], {}))
    return calls


TURNED = [
    ("setAttr", ["goal.translate", 2, 0, 1], {}),
    ("setAttr", ["goal.rotate", 0, 10, 20], {}),
    ("setAttr", ["holder.scale", 1, 1, 3], {}),
    ("setAttr", ["second.rotate", 40, 0, 0], {}),
]
for _kind, _flags_list in (
    ("parentConstraint", ({}, {"maintainOffset": True})),
    ("pointConstraint", ({}, {"maintainOffset": True})),
    ("orientConstraint", ({}, {"maintainOffset": True})),
    ("scaleConstraint", ({}, {"maintainOffset": True})),
    (
        "aimConstraint",
        (
            {"worldUpType": "scene"},
            {"maintainOffset": True},
            {
                "aimVector": (0, 0, 1),
                "upVector": (1, 0, 0),
                "worldUpType": "objectrotation",
                "worldUpObject": "second",
                "worldUpVector": (0, 1, 0),
            },
        ),
    ),
):
    for _number, _flags in enumerate(_flags_list):
        _name = "moved_%s1" % _kind
        CASES["rig"].append(
            (
                "%s staged %d" % (_kind, _number),
                staged() + [(_kind, ["goal", "moved"], dict(_flags))],
                placed(_name, _kind),
            )
        )
        CASES["rig"].append(
            (
                "%s staged then turned %d" % (_kind, _number),
                staged()
                + [(_kind, ["goal", "second", "moved"], dict(_flags))]
                + TURNED,
                placed(_name, _kind),
            )
        )
        CASES["rig"].append(
            (
                "%s staged on two targets %d" % (_kind, _number),
                staged()
                + [
                    (_kind, ["goal", "second", "moved"], dict(_flags)),
                    ("setAttr", [_name + ".w1", 0.25], {}),
                ],
                placed(_name, _kind),
            )
        )

CAMERA_EXTRAS = (
    "motionBlur",
    "shutterAngle",
    "panZoomEnabled",
    "horizontalPan",
    "verticalPan",
    "zoom",
    "horizontalShake",
    "startupCamera",
)
POLED = [
    ("getAttr", ["legIk.poleVector"], {}),
    ("listConnections", ["legIk"], {"connections": True, "plugs": True}),
    ("listRelatives", ["legIk"], {"children": True}),
    (
        "poleVectorConstraint",
        ["legIk_poleVectorConstraint1"],
        {"query": True, "targetList": True},
    ),
    (
        "poleVectorConstraint",
        ["legIk_poleVectorConstraint1"],
        {"query": True, "weightAliasList": True},
    ),
    (
        "listConnections",
        ["legIk_poleVectorConstraint1"],
        {"connections": True, "plugs": True},
    ),
    ("getAttr", ["legIk_poleVectorConstraint1.target"], {"multiIndices": True}),
    ("getAttr", ["legIk_poleVectorConstraint1.offset"], {}),
    ("getAttr", ["legIk_poleVectorConstraint1.restTranslate"], {}),
    ("listAttr", ["legIk_poleVectorConstraint1"], {"userDefined": True}),
]
MATCHED = []
for _attribute in ("translate", "rotate", "scale", "rotatePivot", "scalePivot"):
    MATCHED.append(("getAttr", ["limited." + _attribute], {}))

MATCHED.append(
    ("xform", ["limited"], {"query": True, "worldSpace": True, "matrix": True})
)
CASES["rig"] += [
    (
        "list cameras",
        [],
        [
            ("listCameras", [], {}),
            ("listCameras", [], {"perspective": True}),
            ("listCameras", [], {"orthographic": True}),
        ],
    ),
    (
        "query camera extras",
        [],
        [
            ("camera", [camera], {"query": True, flag: True})
            for camera in ("shotCam1", "persp")
            for flag in iter(CAMERA_EXTRAS)
        ],
    ),
    (
        "edit camera extras",
        [
            (
                "camera",
                ["shotCamShape1"],
                {
                    "edit": True,
                    "motionBlur": True,
                    "shutterAngle": 90,
                    "panZoomEnabled": True,
                    "horizontalPan": 0.1,
                    "verticalPan": 0.2,
                    "zoom": 0.5,
                    "horizontalShake": 0.3,
                },
            )
        ],
        [
            ("camera", ["shotCam1"], {"query": True, flag: True})
            for flag in CAMERA_EXTRAS
        ],
    ),
    (
        "list sets",
        [],
        [
            ("listSets", [], {"object": "body"}),
            ("listSets", [], {"object": "bodyShape"}),
            ("listSets", [], {"object": "body", "type": 1}),
        ],
    ),
    (
        "match a transform",
        [
            ("setAttr", ["leader.rotate", 10, 20, 30], {}),
            ("setAttr", ["leader.scale", 1, 2, 3], {}),
            ("matchTransform", ["limited", "leader"], {}),
        ],
        MATCHED,
    ),
    (
        "match a transform with pivots",
        [
            ("setAttr", ["leader.rotatePivot", 0.5, 0, 0], {}),
            ("matchTransform", ["limited", "leader"], {"pivots": True}),
        ],
        MATCHED,
    ),
    (
        "match a transform's position",
        [
            ("setAttr", ["leader.rotate", 10, 20, 30], {}),
            ("matchTransform", ["limited", "leader"], {"position": True}),
        ],
        MATCHED,
    ),
    (
        "pole vector constrain",
        [("poleVectorConstraint", ["other", "legIk"], {})],
        POLED,
    ),
    (
        "pole vector constrain with a weight",
        [
            (
                "poleVectorConstraint",
                ["other", "legIk"],
                {"weight": 0.5, "name": "poled"},
            )
        ],
        [
            ("getAttr", ["legIk.poleVector"], {}),
            ("listAttr", ["poled"], {"userDefined": True}),
            ("getAttr", ["poled.w0"], {}),
        ],
    ),
    (
        "rename an attribute",
        [
            (
                "addAttr",
                ["leader"],
                {"longName": "extraValue", "attributeType": "double"},
            ),
            ("renameAttr", ["leader.extraValue", "renamedValue"], {}),
        ],
        [
            ("listAttr", ["leader"], {"userDefined": True}),
            ("attributeQuery", ["renamedValue"], {"node": "leader", "exists": True}),
            ("attributeQuery", ["renamedValue"], {"node": "leader", "shortName": True}),
        ],
    ),
    (
        "rename a connected attribute",
        [("renameAttr", ["followParent.leaderW0", "lead"], {})],
        [
            ("listAttr", ["followParent"], {"userDefined": True}),
            (
                "listConnections",
                ["followParent.lead"],
                {"connections": True, "plugs": True},
            ),
            (
                "parentConstraint",
                ["followParent"],
                {"query": True, "weightAliasList": True},
            ),
        ],
    ),
]


def clustered(name, handle):
    return [
        ("ls", [], {"type": ["cluster", "clusterHandle"]}),
        ("ls", [], {"selection": True}),
        ("listRelatives", ["bump"], {"shapes": True}),
        ("listHistory", ["bump"], {}),
        ("getAttr", [handle + ".rotatePivot"], {}),
        ("getAttr", [handle + ".scalePivot"], {}),
        ("getAttr", [handle + "Shape.origin"], {}),
        ("getAttr", [name + ".relative"], {}),
        ("getAttr", [name + ".envelope"], {}),
        ("listConnections", [name], {"connections": True, "plugs": True}),
        ("listConnections", [handle + "Shape"], {"connections": True, "plugs": True}),
        ("getAttr", ["bumpShapeOrig.gtag"], {"multiIndices": True}),
    ]


CASES["rig"] += [
    (
        "cluster a mesh",
        [("cluster", ["bump"], {"name": "bumpCluster"})],
        clustered("bumpCluster", "bumpClusterHandle"),
    ),
    (
        "cluster vertices",
        [("cluster", ["bump.vtx[0:5]"], {})],
        clustered("cluster1", "cluster1Handle"),
    ),
    (
        "cluster relative",
        [("cluster", ["bump"], {"relative": True, "envelope": 0.5})],
        clustered("cluster1", "cluster1Handle"),
    ),
]
LAYER_FLAGS = (
    "children",
    "attribute",
    "parent",
    "mute",
    "lock",
    "solo",
    "weight",
    "override",
    "blendNodes",
    "passthrough",
)
LAYERS = [("animLayer", [], {"query": True, "root": True})]
for _layer in ("BaseAnimation", "layerA", "layerB"):
    for _flag in LAYER_FLAGS:
        LAYERS.append(("animLayer", [_layer], {"query": True, _flag: True}))

for _plug in ("box.tx", "box.ty", "box.tz", "box.rx"):
    LAYERS.append(("animLayer", [[_plug]], {"query": True, "affectedLayers": True}))
    for _layer in ("BaseAnimation", "layerA", "layerB"):
        LAYERS.append(
            ("animLayer", [_layer], {"query": True, "findCurveForPlug": _plug})
        )

CASES["layers"] = [("query layers", [], LAYERS)]
JOINT_STATES = [
    ("getAttr", ["j1.segmentScaleCompensate"], {}),
    ("getAttr", ["j1.jointType"], {}),
    ("getAttr", ["j1.preferredAngle"], {}),
    ("getAttr", ["j1.rotate"], {}),
    ("joint", ["j1"], {"query": True, "scaleCompensate": True}),
    ("joint", ["j1"], {"query": True, "degreeOfFreedom": True}),
]
CASES["rig"] += [
    (
        "make a joint without scale compensation",
        [
            ("select", [], {"clear": True}),
            (
                "joint",
                [],
                {"name": "j1", "position": (1, 0, 0), "scaleCompensate": False},
            ),
        ],
        JOINT_STATES,
    ),
    (
        "make a joint with degrees of freedom",
        [
            ("select", [], {"clear": True}),
            (
                "joint",
                [],
                {"name": "j1", "position": (1, 0, 0), "degreeOfFreedom": "xz"},
            ),
        ],
        JOINT_STATES,
    ),
    (
        "set preferred angles",
        [
            ("select", [], {"clear": True}),
            ("joint", [], {"name": "j1", "position": (1, 0, 0)}),
            ("setAttr", ["j1.rotate", 10, 20, 30], {}),
            ("joint", ["j1"], {"edit": True, "setPreferredAngles": True}),
        ],
        JOINT_STATES,
    ),
    (
        "edit scale compensation",
        [
            ("select", [], {"clear": True}),
            ("joint", [], {"name": "j1", "position": (1, 0, 0)}),
            (
                "joint",
                ["j1"],
                {"edit": True, "scaleCompensate": False, "degreeOfFreedom": "y"},
            ),
        ],
        JOINT_STATES,
    ),
]
ANIMATED_LEADER = [
    ("setKeyframe", ["leader.tx"], {"time": 1, "value": 0}),
    ("setKeyframe", ["leader.tx"], {"time": 5, "value": 8}),
    ("setKeyframe", ["leader.ry"], {"time": 1, "value": 0}),
    ("setKeyframe", ["leader.ry"], {"time": 5, "value": 90}),
]
BAKED = [
    ("listConnections", ["follower"], {"connections": True, "plugs": True}),
    ("ls", [], {"type": "animCurve"}),
]
for _plug in ("follower.tx", "follower.ry"):
    BAKED += [
        ("keyframe", [_plug], {"query": True, "timeChange": True, "valueChange": True}),
        (
            "keyTangent",
            [_plug],
            {"query": True, "inTangentType": True, "outTangentType": True},
        ),
        ("getAttr", [_plug], {"time": 3}),
    ]

CASES["rig"] += [
    (
        "bake a constrained node",
        ANIMATED_LEADER
        + [
            (
                "bakeResults",
                ["follower"],
                {"attribute": ["tx", "ry"], "time": (1, 5), "simulation": True},
            )
        ],
        BAKED,
    ),
    (
        "bake sampled",
        ANIMATED_LEADER
        + [
            (
                "bakeResults",
                ["follower"],
                {
                    "attribute": ["tx", "ry"],
                    "time": (1, 5),
                    "sampleBy": 2,
                    "simulation": True,
                    "preserveOutsideKeys": True,
                },
            )
        ],
        BAKED,
    ),
    (
        "bake sparse",
        ANIMATED_LEADER
        + [
            (
                "bakeResults",
                ["follower"],
                {
                    "attribute": ["tx", "ry"],
                    "time": (1, 5),
                    "simulation": True,
                    "sparseAnimCurveBake": True,
                },
            )
        ],
        BAKED,
    ),
]


def mushed(name):
    return [
        ("ls", [], {"type": "deltaMush"}),
        ("listHistory", ["bump"], {}),
        ("listConnections", [name], {"connections": True, "plugs": True}),
        ("deformer", [name], {"query": True, "geometry": True}),
        ("getAttr", [name + ".smoothingIterations"], {}),
        ("getAttr", [name + ".smoothingStep"], {}),
        ("getAttr", [name + ".pinBorderVertices"], {}),
        ("getAttr", [name + ".envelope"], {}),
        ("ls", [], {"intermediateObjects": True, "type": "mesh"}),
    ]


COPIED = []
for _vertex in (0, 10, 200, 381):
    COPIED.append(
        (
            "skinPercent",
            ["bump2Skin", "bump2.vtx[%d]" % _vertex],
            {"query": True, "value": True},
        )
    )

CASES["rig"] += [
    (
        "delta mush",
        [
            (
                "deltaMush",
                ["bump"],
                {"smoothingIterations": 5, "smoothingStep": 0.3, "name": "bumpMush"},
            )
        ],
        mushed("bumpMush"),
    ),
    (
        "delta mush pinned",
        [
            (
                "deltaMush",
                ["bump"],
                {
                    "smoothingIterations": 2,
                    "smoothingStep": 0.5,
                    "pinBorderVertices": False,
                },
            )
        ],
        mushed("deltaMush1"),
    ),
    (
        "generic deformer",
        [("deformer", ["bump"], {"type": "deltaMush", "name": "bumpMush"})],
        mushed("bumpMush"),
    ),
    (
        "copy skin weights",
        [
            ("duplicate", ["bump"], {"name": "bump2"}),
            (
                "skinCluster",
                ["hip", "knee", "bump"],
                {"toSelectedBones": True, "name": "bumpSkin"},
            ),
            (
                "skinCluster",
                ["hip", "knee", "bump2"],
                {"toSelectedBones": True, "name": "bump2Skin"},
            ),
            (
                "skinPercent",
                ["bumpSkin", "bump.vtx[0:20]"],
                {"transformValue": [("hip", 0.7)]},
            ),
            (
                "copySkinWeights",
                [],
                {
                    "sourceSkin": "bumpSkin",
                    "destinationSkin": "bump2Skin",
                    "noMirror": True,
                    "surfaceAssociation": "closestPoint",
                    "influenceAssociation": "name",
                },
            ),
        ],
        COPIED,
    ),
    (
        "copy skin weights by objects",
        [
            ("duplicate", ["bump"], {"name": "bump2"}),
            (
                "skinCluster",
                ["hip", "knee", "bump"],
                {"toSelectedBones": True, "name": "bumpSkin"},
            ),
            (
                "skinCluster",
                ["hip", "knee", "bump2"],
                {"toSelectedBones": True, "name": "bump2Skin"},
            ),
            (
                "skinPercent",
                ["bumpSkin", "bump.vtx[0:20]"],
                {"transformValue": [("hip", 0.7)]},
            ),
            (
                "copySkinWeights",
                ["bump", "bump2"],
                {
                    "noMirror": True,
                    "surfaceAssociation": "closestPoint",
                    "influenceAssociation": ["name", "closestJoint"],
                },
            ),
        ],
        COPIED,
    ),
]
for _node, _time, _label in (
    ("spline", 6, "insert a key off the middle"),
    ("spline", 2, "insert a key after the first"),
    ("spline", 0, "insert a key before the curve"),
    ("spline", 30, "insert a key after the curve"),
    ("spline", 5, "insert a key where there is one"),
    ("linear", 3, "insert a key on a linear curve"),
    ("clamped", 3, "insert a key on a clamped curve"),
    ("auto", 3, "insert a key on an auto curve"),
    ("step", 3, "insert a key on a stepped curve"),
):
    CASES["curves"].append(
        (
            _label,
            [("setKeyframe", [_node + ".translateX"], {"time": _time, "insert": True})],
            keys(_node + "Curve"),
        )
    )


def latticed(name, mesh="bump"):
    calls = [
        ("ls", [], {"type": ["ffd", "lattice", "baseLattice"]}),
        ("ls", [], {"selection": True}),
        ("ls", [], {"intermediateObjects": True, "type": "mesh"}),
        ("listConnections", [name], {"connections": True, "plugs": True}),
        ("listConnections", [name], {"type": "objectSet"}),
        ("listRelatives", [name + "Lattice", name + "Base"], {"children": True}),
    ]
    if mesh:
        calls.append(("listHistory", [mesh], {}))
    for node in (name + "Lattice", name + "Base"):
        for attribute in ("translate", "rotate", "scale"):
            calls.append(("getAttr", [node + "." + attribute], {}))
    for attribute in ("sDivisions", "tDivisions", "uDivisions"):
        calls.append(("getAttr", [name + "LatticeShape." + attribute], {}))
    for attribute in (
        "outsideLattice",
        "local",
        "localInfluenceS",
        "localInfluenceT",
        "localInfluenceU",
    ):
        calls.append(("getAttr", [name + "." + attribute], {}))
    calls.append(
        (
            "xform",
            [name + "Lattice.pt[*][*][*]"],
            {"query": True, "translation": True, "worldSpace": True},
        )
    )
    return calls


CASES["rig"] += [
    (
        "make a lattice",
        [
            ("select", ["bump"], {}),
            (
                "lattice",
                [],
                {
                    "divisions": [2, 2, 2],
                    "objectCentered": True,
                    "ldivisions": [2, 2, 2],
                },
            ),
        ],
        latticed("ffd1"),
    ),
    (
        "make a named lattice",
        [
            (
                "lattice",
                ["bump"],
                {
                    "divisions": [2, 3, 2],
                    "objectCentered": True,
                    "ldivisions": [2, 2, 2],
                    "name": "flat_ffd",
                    "outsideLattice": 1,
                },
            )
        ],
        latticed("flat_ffd"),
    ),
    (
        "make a lattice on a turned object",
        [
            ("duplicate", ["bump"], {"name": "bump2"}),
            (
                "xform",
                ["bump2"],
                {"translation": [3, 1, 0], "rotation": [0, 30, 10], "scale": [1, 2, 1]},
            ),
            (
                "lattice",
                ["bump2"],
                {
                    "divisions": [3, 2, 2],
                    "objectCentered": True,
                    "ldivisions": [2, 2, 2],
                },
            ),
        ],
        latticed("ffd1", "bump2"),
    ),
    (
        "make a lattice not centered",
        [("lattice", ["bump"], {"divisions": [2, 2, 2], "ldivisions": [2, 2, 2]})],
        latticed("ffd1"),
    ),
    (
        "make a lattice on nothing",
        [
            ("select", [], {"clear": True}),
            (
                "lattice",
                [],
                {
                    "name": "wheel_ffd",
                    "divisions": [2, 9, 5],
                    "ldivisions": [2, 2, 2],
                    "outsideLattice": 1,
                },
            ),
        ],
        latticed("wheel_ffd", None),
    ),
    (
        "make a lattice ignoring the selection",
        [
            ("select", ["bump"], {}),
            (
                "lattice",
                [],
                {
                    "divisions": [5, 5, 2],
                    "ldivisions": [2, 2, 2],
                    "ignoreSelected": True,
                    "scale": [2, 2, 2],
                    "rotation": [0, 0, 11.25],
                    "name": "eye_deform",
                },
            ),
        ],
        latticed("eye_deform", None),
    ),
]


def coloured():
    calls = [
        ("polyColorSet", ["bump"], {"query": True, "allColorSets": True}),
        ("polyColorSet", ["bump"], {"query": True, "currentColorSet": True}),
        ("getAttr", ["bumpShape.clst[0].clsp"], {"size": True}),
        ("getAttr", ["bumpShape.displayColors"], {}),
        ("getAttr", ["bumpShape.displayColorChannel"], {}),
    ]
    for vertex in (0, 5, 100, 381):
        name = "bump.vtx[%d]" % vertex
        calls.append(("polyColorPerVertex", [name], {"query": True, "colorRGB": True}))
        calls.append(("polyColorPerVertex", [name], {"query": True, "alpha": True}))
    return calls


CASES["rig"] += [
    (
        "colour a mesh",
        [("polyColorPerVertex", ["bump"], {"colorRGB": [1, 0, 0]})],
        coloured(),
    ),
    (
        "colour a mesh with alpha",
        [("polyColorPerVertex", ["bump"], {"colorRGB": [0, 1, 0], "alpha": 0.5})],
        coloured(),
    ),
    (
        "colour all vertices",
        [
            (
                "polyColorPerVertex",
                ["bump.vtx[:]"],
                {"colorRGB": [0.2, 0.4, 0.6], "alpha": 1},
            )
        ],
        coloured(),
    ),
    (
        "colour a mesh twice",
        [
            ("polyColorPerVertex", ["bump"], {"colorRGB": [1, 0, 0]}),
            (
                "polyColorPerVertex",
                ["bump"],
                {"colorRGB": [0, 0, 1], "alpha": 0.25, "notUndoable": True},
            ),
        ],
        coloured(),
    ),
    (
        "colour some vertices",
        [("polyColorPerVertex", ["bump.vtx[0:3]"], {"colorRGB": [0, 0, 1]})],
        coloured(),
    ),
    (
        "colour a mesh then a vertex",
        [
            ("polyColorPerVertex", ["bump"], {"colorRGB": [1, 1, 1]}),
            ("polyColorPerVertex", ["bump.vtx[5]"], {"colorRGB": [0.5, 0.5, 0.5]}),
        ],
        coloured(),
    ),
]
CHAIN = [
    ("select", [], {"clear": True}),
    ("joint", [], {"position": [0, 0, 0], "name": "ja"}),
    ("joint", [], {"position": [2, 1, 0], "name": "jb"}),
    ("joint", [], {"position": [4, 3, 1], "name": "jc"}),
]
TURNED = CHAIN + [("setAttr", ["jb.rotate", 10, 20, 30], {})]


def oriented():
    calls = []
    for name in ("ja", "jb", "jc"):
        for attribute in (
            "jointOrient",
            "rotate",
            "translate",
            "scaleOrient",
            "rotateAxis",
        ):
            calls.append(("getAttr", [name + "." + attribute], {}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "translation": True})
        )
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "matrix": True})
        )
    return calls


CASES["rig"] += [
    (
        "orient a joint",
        CHAIN
        + [
            (
                "joint",
                ["ja"],
                {
                    "edit": True,
                    "orientJoint": "xyz",
                    "secondaryAxisOrient": "yup",
                    "zeroScaleOrient": True,
                },
            )
        ],
        oriented(),
    ),
    (
        "orient a chain",
        CHAIN
        + [
            (
                "joint",
                ["ja"],
                {
                    "edit": True,
                    "orientJoint": "xyz",
                    "secondaryAxisOrient": "zup",
                    "children": True,
                    "zeroScaleOrient": True,
                },
            )
        ],
        oriented(),
    ),
    (
        "orient a turned joint",
        TURNED
        + [
            (
                "joint",
                ["jb"],
                {
                    "edit": True,
                    "orientJoint": "xyz",
                    "secondaryAxisOrient": "yup",
                    "zeroScaleOrient": True,
                },
            )
        ],
        oriented(),
    ),
    (
        "orient a joint above a turned one",
        TURNED
        + [
            (
                "joint",
                ["ja"],
                {
                    "edit": True,
                    "orientJoint": "xyz",
                    "secondaryAxisOrient": "yup",
                    "zeroScaleOrient": True,
                },
            )
        ],
        oriented(),
    ),
    (
        "orient an end joint",
        CHAIN
        + [
            (
                "joint",
                ["jc"],
                {
                    "edit": True,
                    "orientJoint": "xyz",
                    "secondaryAxisOrient": "yup",
                    "zeroScaleOrient": True,
                },
            )
        ],
        oriented(),
    ),
]


def bound_extra(skin):
    calls = skinned(skin, "bump", 0, 200, 381)
    calls += [
        ("getAttr", [skin + ".weightDistribution"], {}),
        ("getAttr", [skin + ".bindPreMatrix"], {"multiIndices": True}),
        ("getAttr", [skin + ".bindPreMatrix[0]"], {}),
        ("getAttr", [skin + ".bindPreMatrix[1]"], {}),
        ("listConnections", [skin], {"connections": True, "plugs": True}),
    ]
    return calls


CASES["rig"] += [
    (
        "bind keeping influences",
        [
            (
                "skinCluster",
                ["hip", "knee", "ankle", "bump"],
                {"toSelectedBones": True, "maximumInfluences": 1, "name": "bumpSkin"},
            )
        ],
        bound_extra("bumpSkin"),
    ),
    (
        "bind keeping unused influences",
        [
            (
                "skinCluster",
                ["hip", "knee", "ankle", "bump"],
                {
                    "toSelectedBones": True,
                    "maximumInfluences": 1,
                    "removeUnusedInfluence": False,
                    "name": "bumpSkin",
                },
            )
        ],
        bound_extra("bumpSkin"),
    ),
    (
        "bind by distance",
        [
            (
                "skinCluster",
                ["hip", "knee", "bump"],
                {
                    "toSelectedBones": True,
                    "dropoffRate": 2.0,
                    "maximumInfluences": 2,
                    "weightDistribution": 0,
                    "bindMethod": 0,
                    "name": "bumpSkin",
                },
            )
        ],
        bound_extra("bumpSkin"),
    ),
    (
        "recache bind matrices",
        [
            (
                "skinCluster",
                ["hip", "knee", "bump"],
                {"toSelectedBones": True, "name": "bumpSkin"},
            ),
            ("setAttr", ["knee.translateZ", 3], {}),
            ("skinCluster", ["bumpSkin"], {"edit": True, "recacheBindMatrices": True}),
        ],
        bound_extra("bumpSkin"),
    ),
]


def planed(transform, shape, creator=None):
    calls = [
        ("ls", [], {"selection": True}),
        ("ls", [], {"type": ["mesh", "polyPlane"]}),
        ("listRelatives", [transform], {"children": True}),
        ("listConnections", [shape], {"connections": True, "plugs": True}),
        (
            "polyEvaluate",
            [transform],
            {"vertex": True, "edge": True, "face": True, "uvcoord": True},
        ),
        (
            "xform",
            [transform + ".vtx[*]"],
            {"query": True, "translation": True, "objectSpace": True},
        ),
        (
            "polyListComponentConversion",
            [transform + ".f[0]"],
            {"fromFace": True, "toVertex": True},
        ),
        (
            "polyListComponentConversion",
            [transform + ".f[1]"],
            {"fromFace": True, "toEdge": True},
        ),
        (
            "polyListComponentConversion",
            [transform + ".e[3]"],
            {"fromEdge": True, "toVertex": True},
        ),
        (
            "polyListComponentConversion",
            [transform + ".f[0]"],
            {"fromFace": True, "toUV": True},
        ),
        ("polyUVSet", [transform], {"query": True, "allUVSets": True}),
        ("getAttr", [shape + ".displayColorChannel"], {}),
        ("getAttr", [shape + ".componentTags"], {"multiIndices": True}),
        ("getAttr", [shape + ".componentTags[0].componentTagName"], {}),
        ("getAttr", [shape + ".uvSet[0].uvSetPoints"], {"size": True}),
        ("getAttr", [shape + ".uvSet[0].uvSetPoints[1]"], {}),
    ]
    if creator:
        for attribute in (
            "width",
            "height",
            "subdivisionsWidth",
            "subdivisionsHeight",
            "axis",
            "createUVs",
        ):
            calls.append(("getAttr", [creator + "." + attribute], {}))
    return calls


CASES["rig"] += [
    (
        "make a plane",
        [("polyPlane", [], {})],
        planed("pPlane1", "pPlaneShape1", "polyPlane1"),
    ),
    (
        "make a plane with no history",
        [
            (
                "polyPlane",
                [],
                {
                    "width": 4,
                    "height": 2,
                    "subdivisionsX": 3,
                    "subdivisionsY": 2,
                    "name": "flat",
                    "constructionHistory": False,
                },
            )
        ],
        planed("flat", "flatShape"),
    ),
    (
        "make a facing plane",
        [
            (
                "polyPlane",
                [],
                {"name": "gate", "width": 500, "height": 500, "axis": [0, 0, 1]},
            )
        ],
        planed("gate", "gateShape", "polyPlane1"),
    ),
    (
        "make a plane keeping its proportions",
        [
            (
                "polyPlane",
                [],
                {
                    "name": "cap",
                    "width": 1.5,
                    "height": 1,
                    "subdivisionsX": 6,
                    "subdivisionsY": 4,
                    "axis": [1, 0, 0],
                    "createUVs": 2,
                    "constructionHistory": False,
                },
            )
        ],
        planed("cap", "capShape"),
    ),
    (
        "make a plane facing back",
        [
            (
                "polyPlane",
                [],
                {
                    "name": "back",
                    "subdivisionsX": 4,
                    "subdivisionsY": 4,
                    "axis": [0, 0, -1],
                    "createUVs": 1,
                    "constructionHistory": False,
                },
            )
        ],
        planed("back", "backShape"),
    ),
    (
        "make a plane with no UVs",
        [
            (
                "polyPlane",
                [],
                {
                    "name": "bare",
                    "subdivisionsX": 2,
                    "subdivisionsY": 3,
                    "axis": [0, -1, 0],
                    "createUVs": 0,
                    "constructionHistory": False,
                },
            )
        ],
        planed("bare", "bareShape"),
    ),
    (
        "make two planes",
        [
            ("polyPlane", [], {"subdivisionsX": 1, "subdivisionsY": 1}),
            (
                "polyPlane",
                [],
                {"subdivisionsX": 2, "subdivisionsY": 1, "constructionHistory": False},
            ),
        ],
        planed("pPlane2", "pPlaneShape2"),
    ),
]


def cubed(transform, shape, creator=None):
    calls = planed(transform, shape)
    calls[1] = ("ls", [], {"type": ["mesh", "polyCube"]})
    calls.append(("getAttr", [shape + ".componentTags[5].componentTagContents"], {}))
    if creator:
        for attribute in ("width", "height", "depth", "subdivisionsWidth", "createUVs"):
            calls.append(("getAttr", [creator + "." + attribute], {}))
    return calls


CASES["rig"] += [
    (
        "make a cube",
        [("polyCube", [], {})],
        cubed("pCube1", "pCubeShape1", "polyCube1"),
    ),
    (
        "make a sized cube",
        [
            (
                "polyCube",
                [],
                {
                    "name": "ref",
                    "height": 3,
                    "width": 0.2,
                    "depth": 0.2,
                    "subdivisionsX": 1,
                    "subdivisionsY": 1,
                    "subdivisionsZ": 1,
                },
            )
        ],
        cubed("ref", "refShape", "polyCube1"),
    ),
    (
        "make a cube with no history",
        [
            (
                "polyCube",
                [],
                {"constructionHistory": False, "name": "box", "createUVs": 4},
            )
        ],
        cubed("box", "boxShape"),
    ),
    (
        "make a cube with no UVs",
        [
            (
                "polyCube",
                [],
                {"constructionHistory": False, "width": 2.5, "createUVs": 0},
            )
        ],
        cubed("pCube1", "pCubeShape1"),
    ),
]


def circled(transform, shape, creator=None):
    calls = [
        ("ls", [], {"selection": True}),
        ("ls", [], {"type": ["nurbsCurve", "makeNurbCircle"]}),
        ("listRelatives", [transform], {"children": True}),
        ("listConnections", [shape], {"connections": True, "plugs": True}),
        (
            "xform",
            [transform + ".cv[*]"],
            {"query": True, "translation": True, "objectSpace": True},
        ),
        ("pointPosition", [transform + ".cv[0]"], {}),
        ("getAttr", [shape + ".degree"], {}),
        ("getAttr", [shape + ".spans"], {}),
        ("getAttr", [shape + ".form"], {}),
    ]
    if creator:
        for attribute in ("radius", "normal", "center", "sections", "degree"):
            calls.append(("getAttr", [creator + "." + attribute], {}))
    return calls


CASES["rig"] += [
    (
        "make a circle",
        [("circle", [], {})],
        circled("nurbsCircle1", "nurbsCircleShape1", "makeNurbCircle1"),
    ),
    (
        "make a lying circle",
        [
            (
                "circle",
                [],
                {"normal": [0, 1, 0], "center": [0, 0, 0], "radius": 7, "name": "ctrl"},
            )
        ],
        circled("ctrl", "ctrlShape", "makeNurbCircle1"),
    ),
    (
        "make a square circle",
        [
            (
                "circle",
                [],
                {"normal": [1, 0, 0], "sections": 4, "degree": 1, "name": "ruler"},
            )
        ],
        circled("ruler", "rulerShape", "makeNurbCircle1"),
    ),
    (
        "make a circle with no history",
        [
            (
                "circle",
                [],
                {
                    "normalY": 1,
                    "normalZ": 0,
                    "radius": 0.75,
                    "center": [1, 2, 3],
                    "constructionHistory": False,
                },
            )
        ],
        circled("nurbsCircle1", "nurbsCircleShape1"),
    ),
]


def sphered(transform, shape, creator=None):
    calls = planed(transform, shape)
    calls[1] = ("ls", [], {"type": ["mesh", "polySphere"]})
    if creator:
        for attribute in (
            "radius",
            "subdivisionsAxis",
            "subdivisionsHeight",
            "createUVs",
        ):
            calls.append(("getAttr", [creator + "." + attribute], {}))
    return calls


CASES["rig"] += [
    (
        "make a sphere",
        [("polySphere", [], {})],
        sphered("pSphere1", "pSphereShape1", "polySphere1"),
    ),
    (
        "make a coarse sphere",
        [
            (
                "polySphere",
                [],
                {
                    "subdivisionsAxis": 5,
                    "subdivisionsHeight": 5,
                    "radius": 1.5,
                    "constructionHistory": False,
                },
            )
        ],
        sphered("pSphere1", "pSphereShape1"),
    ),
    (
        "make a named sphere",
        [
            (
                "polySphere",
                [],
                {
                    "name": "ball",
                    "radius": 3,
                    "subdivisionsX": 8,
                    "subdivisionsY": 6,
                    "createUVs": 1,
                },
            )
        ],
        sphered("ball", "ballShape", "polySphere1"),
    ),
]
FILTERED = [
    ("filterExpand", [], {"selectionMask": 31}),
    ("filterExpand", [], {"selectionMask": 32}),
    ("filterExpand", [], {"selectionMask": 34}),
    ("filterExpand", [], {"selectionMask": 12}),
    ("filterExpand", [], {"selectionMask": 31, "expand": False}),
    ("filterExpand", [], {"selectionMask": 34, "fullPath": True}),
    ("filterExpand", ["bump.f[3:5]"], {"selectionMask": 34}),
    ("filterExpand", ["bump.f[3:5]", "bump"], {"selectionMask": 12}),
    ("filterExpand", ["bump.vtx[7]"], {"selectionMask": 34}),
    ("filterExpand", ["bump.e[1:2]"], {"selectionMask": 32, "expand": True}),
]
CASES["rig"] += [
    (
        "filter vertices",
        [("select", ["bump.vtx[0:3]", "bump.f[2]", "blob"], {})],
        FILTERED,
    ),
    (
        "filter faces and edges",
        [("select", ["bump.f[10:12]", "bump.e[4]", "bump"], {})],
        FILTERED,
    ),
    ("filter nothing", [("select", [], {"clear": True})], FILTERED),
]


def stacked(*deformers):
    calls = [
        ("listHistory", ["bump"], {}),
        ("listConnections", ["bumpShape"], {"connections": True, "plugs": True}),
        ("listConnections", ["bumpShapeOrig"], {"connections": True, "plugs": True}),
        ("ls", [], {"intermediateObjects": True, "type": "mesh"}),
    ]
    for deformer in deformers:
        calls.append(
            ("listConnections", [deformer], {"connections": True, "plugs": True})
        )
        calls.append(("deformer", [deformer], {"query": True, "geometry": True}))
    return calls


SKIN = (
    "skinCluster",
    ["hip", "knee", "bump"],
    {"toSelectedBones": True, "name": "bumpSkin"},
)
CASES["rig"] += [
    (
        "cluster a skinned mesh",
        [SKIN, ("cluster", ["bump"], {})],
        stacked("bumpSkin", "cluster1")
        + [("getAttr", ["cluster1Handle.rotatePivot"], {})],
    ),
    (
        "mush a skinned mesh",
        [SKIN, ("deltaMush", ["bump"], {"smoothingIterations": 4})],
        stacked("bumpSkin", "deltaMush1"),
    ),
    (
        "blend in front of a skin",
        [
            ("duplicate", ["bump"], {"name": "target"}),
            SKIN,
            (
                "blendShape",
                ["target", "bump"],
                {"frontOfChain": True, "name": "bumpBlend"},
            ),
        ],
        stacked("bumpSkin", "bumpBlend"),
    ),
    (
        "cluster a clustered mesh",
        [("cluster", ["bump"], {}), ("cluster", ["bump.vtx[0:5]"], {})],
        stacked("cluster1", "cluster2")
        + [("getAttr", ["cluster2Handle.rotatePivot"], {})],
    ),
    (
        "lattice a skinned mesh",
        [SKIN, ("lattice", ["bump"], {"divisions": [2, 2, 2], "objectCentered": True})],
        stacked("bumpSkin", "ffd1") + [("getAttr", ["ffd1Lattice.translate"], {})],
    ),
]
CASES["rig"] += [
    (
        "reorder two deformers",
        [
            SKIN,
            ("cluster", ["bump"], {}),
            ("reorderDeformers", ["cluster1", "bumpSkin", "bump"], {}),
        ],
        stacked("bumpSkin", "cluster1"),
    ),
    (
        "reorder three deformers",
        [
            SKIN,
            ("cluster", ["bump"], {}),
            ("deltaMush", ["bump"], {}),
            ("reorderDeformers", ["bumpSkin", "deltaMush1", "bump"], {}),
        ],
        stacked("bumpSkin", "cluster1", "deltaMush1"),
    ),
    (
        "reorder to the top",
        [
            SKIN,
            ("cluster", ["bump"], {}),
            ("deltaMush", ["bump"], {}),
            ("reorderDeformers", ["bumpSkin", "deltaMush1", "bump"], {}),
            ("reorderDeformers", ["deltaMush1", "bumpSkin", "bump"], {}),
        ],
        stacked("bumpSkin", "cluster1", "deltaMush1"),
    ),
]


for _order in (3, 5):
    CASES["rig"].append(
        (
            "aim a node turned in order %d" % _order,
            staged()
            + [("setAttr", ["moved.rotateOrder", _order], {})]
            + [
                (
                    "aimConstraint",
                    ["goal", "second", "moved"],
                    {"maintainOffset": True, "aimVector": (0, 1, 0)},
                )
            ]
            + TURNED,
            placed("moved_aimConstraint1", "aimConstraint"),
        )
    )


def instanced(*names):
    """What instancing changes: the DAG, the parents and children of each
    node, its connections and the members of the default shading group."""
    calls = [
        ("ls", [], {"dagObjects": True, "long": True}),
        ("ls", [], {"long": True}),
        ("ls", [], {"selection": True, "long": True}),
        ("sets", ["initialShadingGroup"], {"query": True}),
    ]
    for name in names:
        calls.append(("nodeType", [name], {}))
        calls.append(("listRelatives", [name], {"allParents": True, "fullPath": True}))
        calls.append(
            ("listRelatives", [name], {"allDescendents": True, "fullPath": True})
        )
        calls.append(("listConnections", [name], {"connections": True, "plugs": True}))
    return calls


def held(name):
    """The values a new instance takes from the original."""
    return [("getAttr", [name + "." + attribute], {}) for attribute in ("t", "r", "s")]


def instance(*names, **flags):
    return ("instance", list(names), flags)


PAINT = [
    shading("lambert", asShader=True, name="paint"),
    sets(renderable=True, noSurfaceShader=True, empty=True, name="paintSG"),
    connect("paint.outColor", "paintSG.surfaceShader"),
]
CASES["points"] += [
    (
        "instance a mesh",
        [instance("plainCube")],
        instanced("plainCube1", "plainCubeShape") + held("plainCube1"),
    ),
    (
        "instance named twice",
        [instance("plainCube", name="copyA"), instance("plainCube", name="copyA")],
        instanced("copyA", "copyA1"),
    ),
    ("instance a group", [instance("cubes")], instanced("cubes1", "inA", "inAShape")),
    ("instance a child", [instance("inA")], instanced("inA1", "cubes")),
    ("instance a shape", [instance("plainCubeShape")], instanced("plainCube1")),
    (
        "instance two nodes",
        [instance("plainCube", "wavy")],
        instanced("plainCube1", "wavy1"),
    ),
    (
        "instance an instance of the file",
        [instance("soloInstance")],
        instanced("soloInstance1", "soloShape"),
    ),
    (
        "instance an instance made",
        [instance("plainCube"), instance("plainCube1")],
        instanced("plainCube2", "plainCubeShape"),
    ),
    (
        "instance then parent to the world",
        [
            instance("inA"),
            parent("inA1", world=True),
            ("rename", ["inA1", "inCopy"], {}),
        ],
        instanced("inCopy", "inAShape", "cubes"),
    ),
    (
        "instance then parent under a node",
        [
            instance("cubes", name="cubes"),
            set_attr("cubes.visibility", 0),
            parent("cubes1", "hidden"),
        ],
        instanced("cubes1", "hidden", "inA"),
    ),
    (
        "instance then parent the original",
        [instance("inA"), parent("cubes", "hidden")],
        instanced("inA1", "inA", "cubes"),
    ),
    (
        "instance then rename",
        [instance("plainCube"), ("rename", ["plainCube1", "crate"], {})],
        instanced("crate", "plainCube"),
    ),
    ("instance a joint", [instance("skinRoot")], instanced("skinRoot1", "skinTip")),
    (
        "instance the selection",
        [select("plainCube"), instance()],
        instanced("plainCube1"),
    ),
    (
        "instance a member of sets",
        [
            sets("plainCube", name="plainSet"),
            sets("plainCubeShape", name="shapeSet"),
            instance("plainCube"),
        ],
        instanced("plainCube1") + members("plainSet", "shapeSet"),
    ),
    (
        "instance a shaded mesh",
        PAINT + [sets("plainCube", forceElement="paintSG"), instance("plainCube")],
        instanced("plainCube1", "plainCubeShape") + members("paintSG"),
    ),
    (
        "instance a mesh with shaded faces",
        PAINT + [sets("plainCube.f[0]", forceElement="paintSG"), instance("plainCube")],
        instanced("plainCube1", "plainCubeShape") + members("paintSG"),
    ),
    (
        "instance a node with added attributes",
        [
            add("plainCube", longName="extra", attributeType="double"),
            set_attr("plainCube.extra", 3),
            connect("hidden.translateX", "plainCube.translateY"),
            set_attr("plainCube.translateZ", lock=True),
            instance("plainCube"),
        ],
        instanced("plainCube1")
        + held("plainCube1")
        + [
            ("getAttr", ["plainCube1.extra"], {}),
            ("getAttr", ["plainCube1.translateZ"], {"lock": True}),
            ("listAttr", ["plainCube1"], {"userDefined": True}),
        ],
    ),
    (
        "instance a locked node",
        [lock("plainCube"), instance("plainCube")],
        instanced("plainCube1") + [("lockNode", ["plainCube1"], {"query": True})],
    ),
    ("instance a missing node", [instance("nope")], instanced()),
    ("instance nothing", [instance()], instanced()),
]


def exprs(name, *plugs):
    """What an expression made: its node, connections and conversions."""
    calls = [
        ("ls", [], {"type": "expression"}),
        ("ls", [], {"type": "unitConversion"}),
        ("ls", [], {"selection": True}),
    ]
    if name:
        calls += [
            ("listConnections", [name], {"connections": True, "plugs": True}),
            ("getAttr", [name + ".internalExpression"], {}),
            ("getAttr", [name + ".unitOption"], {}),
            ("expression", [name], {"query": True, "string": True}),
        ]
    for plug_name in plugs:
        calls.append(
            ("listConnections", [plug_name], {"connections": True, "plugs": True})
        )
        calls.append(("connectionInfo", [plug_name], {"sourceFromDestination": True}))
    return calls


def expression(text=None, **flags):
    if text is not None:
        flags["string"] = text
    return ("expression", [], flags)


CASES["queries"] += [
    (
        "expression with time",
        [
            expression(
                "direct.translateX = time * 2;\nwhole.translateY = direct.translateX;"
            )
        ],
        exprs("expression1", "direct.translateX", "whole.translateY"),
    ),
    (
        "expression on an object",
        [expression("rotateX = whole.translateZ * 10.0", object="direct", name="ex")],
        exprs("ex", "direct.rotateX", "whole.translateZ")
        + [("expression", ["ex"], {"query": True, "object": True})],
    ),
    (
        "expression of angles",
        [expression("direct.rotateY = whole.rotateX + whole.translateZ;", name="ex")],
        exprs("ex", "direct.rotateY", "whole.rotateX"),
    ),
    (
        "expression without conversions",
        [
            expression(
                "direct.rotateY = whole.rotateX + whole.tz;",
                name="ex",
                unitConversion="none",
            )
        ],
        exprs("ex", "direct.rotateY"),
    ),
    (
        "expression converting angles only",
        [
            expression(
                "direct.rotateY = whole.rotateX + whole.tz;",
                name="ex",
                unitConversion="angularOnly",
            )
        ],
        exprs("ex", "direct.rotateY", "whole.tz"),
    ),
    (
        "expression read and written",
        [
            expression(
                "direct.translateX += 1;\nwhole.sx = direct.translateX;\nfloat $a = whole.sx;",
                name="ex",
            )
        ],
        exprs("ex", "direct.translateX", "whole.sx"),
    ),
    (
        "expression outputs in order",
        [
            expression(
                "direct.sx = direct.sz;\ndirect.sy = 1;\ndirect.sz = 2;", name="ex"
            )
        ],
        exprs("ex"),
    ),
    (
        "expression with vectors and frame",
        [
            expression(
                "vector $p = <<direct.sx, direct.sy, whole.sx>>;\nif (frame == 1) {\n"
                "    direct.sy = $p.x; // direct.sz = 3\n} else {\n"
                '    string $s = "whole.sz";\n    direct.sz = mag($p) % 360;\n}',
                name="ex",
            )
        ],
        exprs("ex"),
    ),
    (
        "expression with functions",
        [
            expression(
                "direct.sx = sin(whole.sx) + abs(-1) + clamp(0, 1, whole.sy);\n"
                "direct.sy = dot(<<1, 0, 0>>, unit(<<1, 1, 0>>)) + linstep(0, 1, 0.5);",
                name="ex",
            )
        ],
        exprs("ex"),
    ),
    (
        "expression with a random number",
        [expression("direct.sx = rand(1);", name="ex")],
        exprs("ex"),
    ),
    (
        "expression of a missing node",
        [expression("nope.tx = 1;", name="ex")],
        exprs(None),
    ),
    (
        "expression of a missing attribute",
        [expression("direct.nope = 1;", name="ex")],
        exprs(None),
    ),
    ("expression of a bare name", [expression("tx = 1;", name="ex")], exprs(None)),
    (
        "expression of a missing bare name",
        [expression("nope = 1;", object="direct", name="ex")],
        exprs(None),
    ),
    (
        "expression on a connected plug",
        [connect("whole.sx", "direct.sx"), expression("direct.sx = 1;", name="ex")],
        exprs(None, "direct.sx"),
    ),
    (
        "expression on a locked plug",
        [set_attr("direct.sx", lock=True), expression("direct.sx = 1;", name="ex")],
        exprs(None, "direct.sx"),
    ),
    (
        "expression on a compound",
        [expression("direct.translate = whole.translate;", name="ex")],
        exprs(None),
    ),
    (
        "two expressions on a plug",
        [
            expression("direct.sx = 1;", name="ex"),
            expression("direct.sx = 2;", name="ex"),
        ],
        exprs("ex"),
    ),
    (
        "expression names",
        [
            expression("direct.sx = 1;", name="direct"),
            expression("direct.sy = 1;", name="direct"),
            expression("direct.sz = 1;", name="ex#"),
            expression("whole.sx = 1;"),
        ],
        exprs("direct1") + exprs("expression1"),
    ),
    ("expression of nothing", [expression(name="ex")], exprs("ex")),
    ("expression of blanks", [expression("   ", name="ex")], exprs("ex")),
    ("expression of a comment", [expression("// nothing", name="ex")], exprs("ex")),
    (
        "expression with a MEL command",
        [expression("direct.sx = `currentTime -q`;", name="ex")],
        exprs("ex"),
    ),
    (
        "expression with short names flag",
        [expression("direct.sx = whole.ry;", name="ex", shortNames=True)],
        exprs("ex"),
    ),
    (
        "expression keeps the selection",
        [select("whole"), expression("direct.sx = 1;", name="ex")],
        exprs("ex"),
    ),
    (
        "expression of booleans and enums",
        [
            expression(
                "direct.visibility = whole.visibility;\ndirect.rotateOrder = 1;",
                name="ex",
            )
        ],
        exprs("ex"),
    ),
    (
        "expression of an element",
        [
            expression(
                "direct.instObjGroups[0].objectGroups[0].objectGroupId = 2;", name="ex"
            )
        ],
        exprs("ex"),
    ),
    (
        "expression with operators",
        [
            expression(
                "direct.sx++;\ndirect.sy = whole.sx == 1;\n"
                "if (whole.sy > 0) direct.sz = 1e-3 + .5 + 2.;\n$v = whole.sz;",
                name="ex",
            )
        ],
        exprs("ex"),
    ),
]
CASES["names"] += [
    (
        "expression with paths",
        [
            expression(
                "ns:target.tx = grpA|cube.ty;\n|grpB|cube.tz = ns:target.ty;", name="ex"
            )
        ],
        exprs("ex", "ns:target.tx", "|grpB|cube.tz"),
    ),
    (
        "expression of a shared name",
        [expression("cube.tx = 1;", name="ex")],
        exprs(None),
    ),
    (
        "expression in a namespace",
        [
            expression("ns:target.tx = 1;", name="ns:ex"),
            expression("ns:target.ty = 1;", name="zz:ex"),
        ],
        exprs("ns:ex") + exprs("ex"),
    ),
]


def mesh_named(transform, shape):
    return [
        create("transform", name=transform),
        create("mesh", name=shape, parent=transform),
    ]


SHAPES = [
    ("ball1", "ballShape1", "x"),
    ("ball1", "ballShape", "x"),
    ("box2", "box2Shape", "crate"),
    ("boxA", "boxShape", "crate"),
    ("ball12", "ball1Shape", "x"),
    ("ball1", "ballOther", "x"),
    ("b1", "bShape2", "x"),
    ("ball1", "ballShape", "x2"),
    ("box", "boxShape", "crate2"),
    ("box2", "box2Shape3", "crate"),
    ("box2", "box2Shape", "crate5"),
    ("box", "boxShapeOrig1", "crate"),
]
for transform, shape, new in SHAPES:
    CASES["names"].append(
        (
            "rename %s with %s to %s" % (transform, shape, new),
            mesh_named(transform, shape) + [("rename", [transform, new], {})],
            [("listRelatives", [new], {"shapes": True, "fullPath": True})],
        )
    )

CASES["points"] += [
    (
        "instance then parent relative",
        [instance("cubes", name="cubes"), parent("cubes1", "hidden", relative=True)],
        instanced("cubes1", "hidden", "inA"),
    ),
    (
        "instance then parent the original relative",
        [instance("inA"), parent("cubes", "hidden", relative=True)],
        instanced("inA1", "inA", "cubes", "hidden"),
    ),
]
CASES["points"] += [
    (
        "instance then parent under a later node",
        [
            instance("cubes", name="cubes"),
            ("group", [], {"empty": True, "name": "mirrorPlane"}),
            parent("cubes1", "mirrorPlane"),
        ],
        instanced("cubes1", "mirrorPlane", "inA"),
    ),
]
WHEEL = """float $perimeter = whole.sx;
vector $previous, $current, $velocity;
float $roll;
$previous = <<direct.sx, direct.sy, direct.sz>>;
$current = <<whole.tx, whole.ty, whole.tz>>;
if (frame == 1)
{
    $velocity = <<0, 0, 0>>;
    direct.sx = $current.x;
} else {
    $velocity = $current - $previous;
    direct.sy += mag($velocity) * dot(unit($velocity), <<1, 0, 0>>);
    $roll = direct.sy / $perimeter * 360;
}
whole.rx = ($roll + whole.sy * time * 360) % 360;
direct.sz = $current.z;
"""
CASES["queries"] += [
    (
        "expression with surrounding blanks",
        [expression("\n  direct.sx = 1;\n\n", name="ex")],
        exprs("ex"),
    ),
    (
        "expression on a missing object",
        [expression("direct.sx = 1;", object="nope", name="ex")],
        exprs(None),
    ),
    (
        "expression like a wheel",
        [expression(WHEEL, name="ex")],
        exprs("ex", "whole.rx"),
    ),
]
CASES["names"] += [
    (
        "expression on an object in a namespace",
        [expression("tx = ty;", object="ns:target", name="ex")],
        exprs("ex") + [("expression", ["ex"], {"query": True, "object": True})],
    ),
]


MULTIS = [
    ("listAttr", ["blobShapes.w"], {"multi": True}),
    ("listAttr", ["blobShapes.weight"], {"multi": True}),
    ("listAttr", ["blobShapes"], {"multi": True, "string": "weight"}),
    ("listAttr", ["blobShapes"], {"multi": True, "string": "w*"}),
    ("listAttr", ["blobShapes.it[0].itg"], {"multi": True}),
    ("listAttr", ["blobShapes.it"], {"multi": True, "shortNames": True}),
    ("listAttr", ["bodySkin.ma"], {"multi": True, "shortNames": True}),
    ("listAttr", ["bodySkin.matrix"], {"multi": True}),
    ("listAttr", ["bodySkin.ma[*]"], {"multi": True, "shortNames": True}),
    ("listAttr", ["bodySkin.wl[0].w"], {"multi": True, "shortNames": True}),
    ("listAttr", ["bodySkin.wl[0].w"], {"multi": True}),
    ("listAttr", ["bodySkin.wl[1]"], {"multi": True, "shortNames": True}),
    ("listAttr", ["bodySkin.lockWeights"], {"multi": True}),
    ("listAttr", ["bodySkin"], {"multi": True, "string": "matrix"}),
    ("listAttr", ["hip.translate"], {"multi": True}),
    ("listAttr", ["hip.translateX"], {"multi": True}),
    ("listAttr", ["hip.nope"], {"multi": True}),
    ("listAttr", ["legIk.poleVector"], {"multi": True, "shortNames": True}),
]
CASES["rig"] += [
    ("list the elements of multis", [], MULTIS),
    (
        "list plugs with no multi flag",
        [],
        [
            ("listAttr", ["hip.translate"], {}),
            ("listAttr", ["hip.translateX"], {"shortNames": True}),
            ("listAttr", ["bodySkin.matrix"], {}),
            ("listAttr", ["bodySkin.wl[0]"], {}),
            ("listAttr", ["bodySkin.wl[0].w"], {"shortNames": True}),
        ],
    ),
    (
        "list an aliased multi with no multi flag",
        [],
        [("listAttr", ["blobShapes.w"], {})],
    ),
    (
        "list aliased elements by short names",
        [],
        [
            ("listAttr", ["blobShapes.w"], {"multi": True, "shortNames": True}),
            ("listAttr", ["blobShapes.w[0]"], {"multi": True}),
            ("listAttr", ["blobShapes.w[0]"], {}),
        ],
    ),
    (
        "list the elements of multis set further",
        [
            set_attr("blobShapes.w[3]", 0.5),
            ("aliasAttr", ["extra", "blobShapes.w[3]"], {}),
        ],
        MULTIS,
    ),
]

TRACED = [
    ("listHistory", ["body"], {"allConnections": True}),
    ("listHistory", ["blob"], {"allConnections": True}),
    ("listHistory", ["blob"], {"allConnections": True, "breadthFirst": True}),
    ("listHistory", ["blob"], {"allConnections": True, "future": True}),
    (
        "listHistory",
        ["blob"],
        {"allConnections": True, "future": True, "breadthFirst": True},
    ),
    ("listHistory", ["blobShapes"], {"allConnections": True, "future": True}),
    ("listHistory", ["shotCam"], {"allConnections": True}),
    ("listHistory", ["follower"], {"allConnections": True}),
    ("listHistory", ["follower"], {"allConnections": True, "breadthFirst": True}),
    ("listHistory", ["leader"], {"allConnections": True, "future": True}),
    ("listHistory", ["hip"], {"allConnections": True, "levels": 1}),
    ("listHistory", ["hip"], {"allConnections": True, "future": True, "levels": 1}),
    ("listHistory", ["body"], {"groupLevels": True}),
    ("listHistory", ["follower"], {"groupLevels": True}),
    ("listHistory", ["blob"], {"groupLevels": True, "pruneDagObjects": True}),
    ("listHistory", ["body"], {"historyAttr": True, "levels": 1}),
    ("listHistory", ["body"], {"historyAttr": True, "pruneDagObjects": True}),
    ("listHistory", ["blob"], {"historyAttr": True}),
    ("listHistory", ["follower"], {"historyAttr": True}),
    (
        "listHistory",
        ["body", "blob"],
        {
            "future": False,
            "pruneDagObjects": True,
            "fastIteration": True,
            "leaf": False,
        },
    ),
    ("listHistory", ["body"], {"fastIteration": True}),
    ("listHistory", ["follower"], {"fastIteration": True}),
]
UNDONE = []
for _flag in ("undoName", "undoQueueEmpty", "redoName", "redoQueueEmpty", "state"):
    UNDONE.append(("undoInfo", [], {"query": True, _flag: True}))
LOCKED_NAMES = []
for _node in ("hip", "leader", "pelvis"):
    for _flag in ("lock", "lockName", "lockUnpublished"):
        LOCKED_NAMES.append(("lockNode", [_node], {"query": True, _flag: True}))
LOCKED_NAMES.append(("ls", ["hip", "leader", "pelvis"], {}))
ABOUT = [
    ("about", [], {"batch": True}),
    ("about", [], {"version": True}),
    ("about", [], {"majorVersion": True}),
    ("about", [], {"query": True, "version": True}),
    ("about", [], {"query": True, "batch": True}),
]
CASES["rig"] += [
    ("list history through every connection", [], TRACED),
    ("undo names of a new session", [], UNDONE),
    ("undo names after an edit", [set_attr("hip.radius", 2)], UNDONE),
    ("about the session", [], ABOUT),
    ("about the API version", [], [("about", [], {"apiVersion": True})]),
    (
        "lock the name of a node then unlock it with the flag off",
        [
            ("lockNode", ["hip"], {"lockName": True, "lock": False}),
            ("lockNode", ["hip"], {"lockName": False}),
            ("rename", ["hip", "pelvis"], {}),
        ],
        LOCKED_NAMES,
    ),
    (
        "unlock the name of a node with both flags off",
        [
            ("lockNode", ["hip"], {"lockName": True, "lock": False}),
            ("lockNode", ["hip"], {"lockName": False, "lock": False}),
            ("rename", ["hip", "pelvis"], {}),
        ],
        LOCKED_NAMES,
    ),
    (
        "unlock the name of a node",
        [("lockNode", ["hip"], {"lockName": True, "lock": False})],
        LOCKED_NAMES,
    ),
    (
        "lock the name of a node then rename it",
        [
            ("lockNode", ["hip"], {"lockName": True}),
            ("rename", ["hip", "pelvis"], {}),
        ],
        LOCKED_NAMES,
    ),
    (
        "lock the name of a node then unlock it",
        [
            ("lockNode", ["hip"], {"lockName": True, "lock": True}),
            ("lockNode", ["hip"], {"lockName": True, "lock": False}),
            ("rename", ["hip", "pelvis"], {}),
        ],
        LOCKED_NAMES,
    ),
    (
        "unlock the name of a locked node",
        [
            ("lockNode", ["hip"], {}),
            ("lockNode", ["hip"], {"lockName": True, "lock": False}),
            ("rename", ["hip", "pelvis"], {}),
        ],
        LOCKED_NAMES,
    ),
    (
        "parent a joint without the inverse scale",
        [parent("ankle", "leader", relative=True, noInvScale=True)],
        jointed("ankle", "knee"),
    ),
    (
        "parent a joint to the world without the inverse scale",
        [parent("knee", world=True, relative=True, noInvScale=True)],
        jointed("knee", "ankle"),
    ),
    (
        "parent a joint under a joint without the inverse scale",
        [
            ("createNode", ["joint"], {"name": "loose"}),
            parent("loose", "hip", relative=True, noInvScale=True),
        ],
        jointed("loose", "hip"),
    ),
]

LISTED = [
    ("listAttr", ["shown"], {"visible": True}),
    ("listAttr", ["shown"], {"userDefined": True, "visible": True}),
    ("listAttr", ["shown"], {"userDefined": True, "settable": True}),
    ("listAttr", ["shown"], {"userDefined": True, "settable": True, "visible": True}),
    (
        "listAttr",
        ["shown"],
        {"scalar": True, "settable": True, "userDefined": True, "visible": True},
    ),
    ("listAttr", ["shown"], {"keyable": True, "visible": True, "unlocked": True}),
    (
        "listAttr",
        ["shown"],
        {
            "settable": True,
            "unlocked": True,
            "keyable": True,
            "visible": True,
            "userDefined": False,
        },
    ),
    ("listAttr", ["direct"], {"settable": True, "keyable": True}),
    ("listAttr", ["shown"], {"category": "nothing"}),
    ("listAttr", ["shown"], {"userDefined": True, "category": "nothing"}),
]
ENUMS = [
    ("attributeQuery", ["choice"], {"node": "shown", "enum": True}),
    ("attributeQuery", ["ranged"], {"node": "shown", "enum": True}),
    ("attributeQuery", ["rotateOrder"], {"node": "shown", "enum": True}),
    ("attributeQuery", ["tint"], {"node": "shown", "numberOfChildren": True}),
    ("attributeQuery", ["ranged"], {"node": "shown", "numberOfChildren": True}),
    ("attributeQuery", ["translate"], {"node": "shown", "numberOfChildren": True}),
    ("attributeQuery", ["ranged"], {"node": "shown", "range": True}),
    ("attributeQuery", ["turn"], {"node": "shown", "range": True}),
    ("attributeQuery", ["translateX"], {"node": "shown", "range": True}),
    ("attributeQuery", ["choice"], {"node": "shown", "range": True}),
    ("attributeQuery", ["ranged"], {"node": "shown", "softRange": True}),
]
SILENT = [
    ("getAttr", ["shown.ranged"], {"silent": True}),
    ("getAttr", ["shown.nope"], {"silent": True}),
    ("getAttr", ["nope.translateX"], {"silent": True}),
    ("getAttr", ["shown.tint"], {"silent": True}),
    ("getAttr", ["shown.atMatrix"], {"silent": True}),
    ("getAttr", ["blockShape.outMesh"], {"silent": True}),
    ("getAttr", ["shown.link"], {"silent": True}),
    ("getAttr", ["shown.ranged"], {"silent": True, "lock": True}),
]
ALL_SETS = [
    ("listSets", [], {"allSets": True}),
    ("listSets", [], {"object": "blockShape", "type": 2}),
    ("listSets", [], {"object": "blockShape", "type": 1}),
    ("listSets", [], {"object": "blockShape"}),
    ("listSets", [], {"object": "block"}),
    ("listSets", [], {"object": "source1"}),
    ("listSets", [], {"object": "source1", "extendToShape": True}),
    ("listSets", [], {"allSets": True, "type": 1}),
    ("listSets", [], {"allSets": True, "type": 2}),
]


def proxied(*plugs):
    """What a proxy attribute is and what it holds."""
    calls = [
        ("listAttr", ["direct"], {"userDefined": True}),
        ("listConnections", ["direct"], {"connections": True, "plugs": True}),
        ("getAttr", ["direct.mirror"], {}),
        ("getAttr", ["direct.mirror"], {"type": True}),
        ("getAttr", ["direct.mirror"], {"keyable": True}),
        ("getAttr", ["direct.mirror"], {"settable": True}),
        ("addAttr", ["direct.mirror"], {"query": True, "usedAsProxy": True}),
        ("addAttr", ["direct.mirror"], {"query": True, "attributeType": True}),
        ("addAttr", ["direct.mirror"], {"query": True, "hasMinValue": True}),
        ("addAttr", ["direct.mirror"], {"query": True, "hasMaxValue": True}),
        ("addAttr", ["direct.mirror"], {"query": True, "minValue": True}),
        ("addAttr", ["direct.mirror"], {"query": True, "maxValue": True}),
        ("addAttr", ["direct.mirror"], {"query": True, "defaultValue": True}),
        ("addAttr", ["direct.mirror"], {"query": True, "enumName": True}),
        ("attributeQuery", ["mirror"], {"node": "direct", "listChildren": True}),
    ]
    for name in plugs:
        calls.append(("addAttr", [name], {"query": True, "usedAsProxy": True}))
        calls.append(("addAttr", [name], {"query": True, "hasMaxValue": True}))
        calls.append(("addAttr", [name], {"query": True, "hasMinValue": True}))
        calls.append(("getAttr", [name], {}))
        calls.append(("listConnections", [name], {"connections": True, "plugs": True}))
    return calls


CASES["queries"] += [
    ("list settable and visible attributes", [], LISTED),
    (
        "list every settable attribute",
        [],
        [
            ("listAttr", ["shown"], {"settable": True}),
            ("listAttr", ["shown"], {"settable": True, "scalar": True}),
            ("listAttr", ["block"], {"settable": True}),
        ],
    ),
    (
        "list settable attributes once locked and connected",
        [
            ("setAttr", ["shown.ranged"], {"lock": True}),
            connect("source1.scaleY", "shown.hiddenOne"),
            ("setAttr", ["shown.choice"], {"keyable": False, "channelBox": True}),
            ("setAttr", ["shown.translateX"], {"lock": True}),
            ("setAttr", ["shown.scaleX"], {"keyable": False}),
        ],
        LISTED,
    ),
    ("query enums and numbers of children", [], ENUMS),
    ("get attributes silently", [], SILENT),
    ("list all sets", [], ALL_SETS),
    (
        "add a proxy attribute",
        [add("direct", longName="mirror", proxy="shown.ranged")],
        proxied("shown.ranged"),
    ),
    (
        "add a proxy attribute not keyable",
        [add("direct", longName="mirror", proxy="shown.ranged", keyable=False)],
        proxied("shown.ranged"),
    ),
    (
        "add a proxy attribute with a short name",
        [add("direct", longName="mirror", shortName="mi", proxy="shown.turn")],
        proxied("shown.turn"),
    ),
    (
        "add a proxy of an enum",
        [add("direct", longName="mirror", proxy="shown.choice")],
        proxied("shown.choice"),
    ),
    (
        "add a proxy of a compound",
        [add("direct", longName="mirror", proxy="shown.tint")],
        proxied("shown.tint", "shown.tintR"),
    ),
    (
        "add a proxy of a built-in attribute",
        [add("direct", longName="mirror", proxy="source1.translateX")],
        proxied("source1.translateX"),
    ),
    (
        "add a proxy of a connected attribute",
        [add("direct", longName="mirror", proxy="shown.driven")],
        proxied("shown.driven"),
    ),
    (
        "add a proxy of a missing attribute",
        [add("direct", longName="mirror", proxy="shown.nope")],
        proxied(),
    ),
    (
        "add a proxy of a proxy",
        [
            add("direct", longName="mirror", proxy="shown.ranged"),
            add("whole", longName="again", proxy="direct.mirror"),
        ],
        proxied("shown.ranged", "whole.again"),
    ),
    (
        "set a proxy attribute",
        [
            add("direct", longName="mirror", proxy="shown.ranged"),
            set_attr("direct.mirror", 1.5),
        ],
        proxied("shown.ranged"),
    ),
    (
        "set the attribute a proxy mirrors",
        [
            add("direct", longName="mirror", proxy="shown.ranged"),
            set_attr("shown.ranged", 1.25),
        ],
        proxied("shown.ranged"),
    ),
]

SEEN = [
    ("ls", [], {"type": "mesh", "visible": True}),
    ("ls", ["cubes"], {"dagObjects": True, "visible": True, "type": "mesh"}),
    (
        "ls",
        ["hidden", "hiddenShape", "plainCube", "plainCubeShape", "cubes", "inA"],
        {"visible": True},
    ),
    ("ls", [], {"long": True, "shapes": True, "noIntermediate": True, "visible": True}),
    ("ls", [], {"visible": True}),
    ("ls", [], {"dependencyNodes": True}),
    ("ls", ["plainCube"], {"showNamespace": True}),
    ("ls", [], {"type": "joint", "showNamespace": True}),
    ("ls", [], {"hilite": True}),
    ("ls", [], {"hilite": True, "transforms": True}),
    ("ls", [], {"orderedSelection": True}),
    ("ls", [], {"orderedSelection": True, "flatten": True}),
    ("ls", [], {"orderedSelection": True, "long": True, "type": "joint"}),
    ("ls", [], {"orderedSelection": True, "long": True, "transforms": True}),
    ("ls", [], {"selection": True}),
]
CASES["points"] += [
    ("list visible nodes", [], SEEN),
    (
        "list visible nodes once hidden",
        [
            set_attr("cubes.visibility", False),
            set_attr("plainCubeShape.lodVisibility", False),
            set_attr("tweaked.template", True),
            set_attr("solo.overrideEnabled", True),
            set_attr("solo.overrideVisibility", False),
            set_attr("wavyShape.intermediateObject", True),
            ("createDisplayLayer", [], {"name": "hiddenLayer", "empty": True}),
            ("editDisplayLayerMembers", ["hiddenLayer", "latticed"], {}),
            set_attr("hiddenLayer.visibility", False),
        ],
        SEEN,
    ),
    (
        "list an ordered selection",
        [select("skinTip", "plainCube", "skinRoot")],
        SEEN,
    ),
    (
        "list an ordered selection with components",
        [select("skinTip", "plainCube", "skinRoot", "wavy.cv[1]", "wavy.cv[0]")],
        SEEN,
    ),
    (
        "parent a shape under a second transform",
        [parent("plainCubeShape", "cubes", shape=True, addObject=True)],
        instanced("plainCube", "cubes", "plainCubeShape"),
    ),
    (
        "parent a shape under a second transform relative",
        [parent("plainCubeShape", "hidden", relative=True, shape=True, addObject=True)],
        instanced("plainCube", "hidden", "plainCubeShape"),
    ),
    (
        "parent a transform under a second one",
        [parent("inA", "plainCube", addObject=True)],
        instanced("inA", "plainCube", "cubes"),
    ),
    (
        "parent a transform under a second one without the flag for shapes",
        [parent("plainCubeShape", "cubes", addObject=True)],
        instanced("plainCube", "cubes"),
    ),
    (
        "parent the selection under a second transform",
        [select("plainCubeShape", "cubes"), parent(addObject=True, shape=True)],
        instanced("plainCube", "cubes"),
    ),
    (
        "parent a shape twice under a transform",
        [
            parent("plainCubeShape", "cubes", shape=True, addObject=True),
            parent("plainCubeShape", "cubes", shape=True, addObject=True),
        ],
        instanced("plainCube", "cubes"),
    ),
    (
        "remove an instance of a shape",
        [parent("soloInstance|soloShape", removeObject=True, shape=True)],
        instanced("solo", "soloInstance"),
    ),
    (
        "remove the first instance of a shape",
        [parent("solo|soloShape", removeObject=True, shape=True)],
        instanced("solo", "soloInstance"),
    ),
    (
        "remove the only parent of a shape",
        [parent("plainCube|plainCubeShape", removeObject=True, shape=True)],
        instanced("plainCube"),
    ),
    (
        "remove an instance made of a transform",
        [
            parent("inA", "plainCube", addObject=True),
            parent("plainCube|inA", removeObject=True),
        ],
        instanced("inA", "plainCube", "cubes"),
    ),
    (
        "parent to the world without removing",
        [parent("inA", "inB", world=True, removeObject=False)],
        instanced("cubes", "inA", "inB"),
    ),
]

CASES["transforms"] += [
    (
        "rotate relative in object space by axes",
        [
            (
                "rotate",
                [10, 20, 30, "pivoted"],
                {"objectSpace": True, "relative": True, "rotateXYZ": True},
            )
        ],
        pivots("pivoted"),
    ),
    (
        "rotate a child relative in object space by axes",
        [
            (
                "rotate",
                [10, 20, 30, "kid"],
                {"objectSpace": True, "relative": True, "rotateXYZ": True},
            )
        ],
        pivots("kid"),
    ),
    (
        "rotate another order relative in object space by axes",
        [
            ("setAttr", ["pivoted.rotateOrder", 3], {}),
            (
                "rotate",
                [10, 20, 30, "pivoted"],
                {"objectSpace": True, "relative": True, "rotateXYZ": True},
            ),
        ],
        pivots("pivoted"),
    ),
    (
        "scale relative in world space about a pivot",
        [
            (
                "scale",
                [2, 3, 4, "pivoted"],
                {"pivot": [1, 2, 3], "relative": True, "worldSpace": True},
            )
        ],
        pivots("pivoted"),
    ),
    (
        "scale a child relative in world space about a pivot",
        [
            (
                "scale",
                [2, 2, 2, "kid"],
                {"pivot": [1, 2, 3], "relative": True, "worldSpace": True},
            )
        ],
        pivots("kid"),
    ),
    (
        "scale relative in world space",
        [("scale", [2, 3, 4, "pivoted"], {"relative": True, "worldSpace": True})],
        pivots("pivoted"),
    ),
]


CASES["names"] += [
    (
        "list the namespaces of nodes",
        [],
        [
            ("ls", [], {"type": "transform", "showNamespace": True}),
            ("ls", [], {"type": "transform", "showNamespace": True, "long": True}),
            ("ls", [], {"type": "transform", "showNamespace": True, "showType": True}),
        ],
    ),
]


def under(*names):
    """The children of nodes, and what is selected."""
    calls = []
    for name in names:
        calls.append(("listRelatives", [name], {"children": True, "fullPath": True}))
    calls.append(("ls", [], {"selection": True}))
    return calls


def several_shapes(transform, *shapes):
    calls = [("createNode", ["transform"], {"name": transform})]
    for shape in shapes:
        calls.append(
            ("createNode", ["nurbsCurve"], {"name": shape, "parent": transform})
        )
    return calls


CASES["names"] += [
    (
        "rename a transform with numbered shapes",
        several_shapes("ctl", "ctlShape5", "ctlShape9", "ctlOther")
        + [("rename", ["ctl", "arm"], {})],
        under("arm"),
    ),
    (
        "rename a transform with shapes to a numbered name",
        several_shapes("ctl", "ctlShape", "ctlShape1", "ctlShape2")
        + [("rename", ["ctl", "leg3"], {})],
        under("leg3"),
    ),
    (
        "rename a numbered transform with several shapes",
        several_shapes("ball1", "ballShape1", "ballShape2", "ball1Other")
        + [("rename", ["ball1", "orb"], {})],
        under("orb"),
    ),
    (
        "rename a transform onto the name of a shape of another",
        several_shapes("ctl", "ctlShape", "armShape")
        + [("rename", ["ctl", "arm"], {})],
        under("arm"),
    ),
    (
        "duplicate a numbered transform",
        several_shapes("ball1", "ballShape1", "ball1Other", "unrelated")
        + [("duplicate", ["ball1"], {}), ("duplicate", ["ball1"], {"name": "orb7"})],
        under("ball1", "ball2", "orb7"),
    ),
    (
        "duplicate a transform with numbered shapes",
        several_shapes("arm", "armShape", "armShape1", "armOther")
        + [("duplicate", ["arm"], {})],
        under("arm", "arm1"),
    ),
    (
        "set a namespace by a relative name",
        [
            space(None, addNamespace="outer"),
            space(None, addNamespace="inner", parent="outer"),
            space(None, setNamespace="outer"),
            space(None, setNamespace="inner"),
        ],
        SPACES
        + [
            ("namespace", [], {"exists": "inner"}),
            ("namespace", [], {"exists": ":outer:inner"}),
            ("namespace", [], {"exists": "outer"}),
            ("namespace", [], {"exists": ":ns"}),
        ],
    ),
    (
        "set a relative namespace the current one lacks",
        [space(None, setNamespace="ns"), space(None, setNamespace="ns")],
        SPACES,
    ),
    (
        "rename a namespace onto another",
        [space(None, addNamespace="taken"), space(None, rename=("ns", "taken"))],
        SPACES,
    ),
    (
        "rename a namespace under a parent",
        [
            space(None, addNamespace="outer"),
            space(None, rename=("ns", "moved"), parent="outer"),
        ],
        SPACES,
    ),
    (
        "rename a namespace by a relative name",
        [
            space(None, addNamespace="sub", parent="ns"),
            space(None, setNamespace="ns"),
            space(None, rename=("sub", "other")),
        ],
        SPACES,
    ),
    (
        "merge a namespace onto taken names",
        [
            ("createNode", ["transform"], {"name": "target"}),
            ("createNode", ["transform"], {"name": "ns:other"}),
            space(None, removeNamespace="ns", mergeNamespaceWithRoot=True),
        ],
        SPACES,
    ),
    (
        "merge a namespace with its parent onto taken names",
        [
            space(None, addNamespace="sub", parent="ns"),
            ("createNode", ["transform"], {"name": "ns:sub:target"}),
            space(None, removeNamespace="ns:sub", mergeNamespaceWithParent=True),
        ],
        SPACES,
    ),
    (
        "remove a namespace by a relative name",
        [
            space(None, addNamespace="sub", parent="ns"),
            space(None, setNamespace="ns"),
            space(None, removeNamespace="sub"),
        ],
        SPACES,
    ),
]

RENAMED = [
    ("listAttr", ["shown"], {"userDefined": True}),
    ("getAttr", ["shown.my_attr"], {}),
    ("attributeQuery", ["my_attr"], {"node": "shown", "shortName": True}),
]
CASES["queries"] += [
    (
        "rename an attribute to a name with a space",
        [("renameAttr", ["shown.ranged", "my attr"], {})],
        RENAMED,
    ),
    (
        "rename an attribute to names Maya refuses",
        [
            ("renameAttr", ["shown.ranged", "a.b"], {}),
            ("renameAttr", ["shown.turn", "1x"], {}),
        ],
        RENAMED,
    ),
]

FRESH = [("createNode", ["transform"], {"name": "fresh"})]
CASES["curves"] += [
    (
        "key at several times",
        FRESH
        + [
            (
                "setKeyframe",
                ["fresh"],
                {"attribute": "translateX", "time": (1, 2), "value": 3},
            )
        ],
        keys("fresh.translateX"),
    ),
    (
        "key at one time in a list",
        FRESH + [("setKeyframe", ["fresh.translateY"], {"time": [4], "value": 1})],
        keys("fresh.translateY"),
    ),
    (
        "bake a range given as text",
        FRESH + [("bakeResults", ["fresh.translateX"], {"time": "1:4"})],
        [("ls", [], {"type": "animCurve"})],
    ),
]


def posed(skin, pose):
    """A new skin cluster with the bind pose Maya makes for its joints."""
    calls = bound_extra(skin)
    calls += [
        ("ls", [], {"type": "dagPose"}),
        ("listConnections", [pose], {"connections": True, "plugs": True}),
    ]
    for multi in ("members", "parents", "worldMatrix", "xformMatrix"):
        calls.append(("getAttr", [pose + "." + multi], {"multiIndices": True}))
    for index in range(4):
        calls.append(("getAttr", ["%s.xformMatrix[%d]" % (pose, index)], {}))
    return calls


def chain_under(parent_type):
    return [
        ("createNode", [parent_type], {"name": "above"}),
        ("setAttr", ["above.translate", 1, 2, 3], {}),
        ("createNode", ["joint"], {"name": "ja", "parent": "above"}),
        ("createNode", ["joint"], {"name": "jb", "parent": "ja"}),
        ("setAttr", ["jb.translateY", 2], {}),
        (
            "skinCluster",
            ["ja", "jb", "bump"],
            {"toSelectedBones": True, "name": "bumpSkin"},
        ),
    ]


CASES["rig"] += [
    (
        "set one skin weight given as a pair",
        [
            (
                "skinPercent",
                ["bodySkin", "body.vtx[0]"],
                {"transformValue": ("hip", 1.0)},
            )
        ],
        BODY,
    ),
    (
        "set one blend shape weight given as a pair",
        [("blendShape", ["blobShapes"], {"edit": True, "weight": (0, 0.5)})],
        [("getAttr", ["blobShapes.w[0]"], {})],
    ),
    (
        "make a camera named with digits",
        [("camera", [], {"name": "cam6"})],
        [
            ("ls", [], {"type": "camera"}),
            ("ls", [], {"selection": True}),
            ("listRelatives", ["cam1"], {"children": True}),
        ],
    ),
    (
        "bind joints under a group",
        chain_under("transform"),
        posed("bumpSkin", "bindPose2"),
    ),
    (
        "bind joints under a joint that is no influence",
        chain_under("joint"),
        posed("bumpSkin", "bindPose2"),
    ),
]

CASES["points"] += [
    (
        "make a layer of a missing node",
        [("createDisplayLayer", ["nope"], {"name": "broken"})],
        [("ls", [], {"type": "displayLayer"})],
    ),
    (
        "reorder next to an instance",
        [
            parent("plainCubeShape", "hidden", shape=True, addObject=True),
            ("reorder", ["hiddenShape"], {"back": True}),
        ],
        instanced("plainCube", "hidden"),
    ),
]


NAMED_COPIES = [
    ("createNode", ["transform"], {"name": "grp"}),
    ("createNode", ["transform"], {"name": "box", "parent": "grp"}),
    ("createNode", ["mesh"], {"name": "boxShape", "parent": "box"}),
    ("createNode", ["transform"], {"name": "taken", "parent": "grp"}),
    ("createNode", ["transform"], {"name": "elsewhere"}),
    ("createNode", ["transform"], {"name": "other", "parent": "elsewhere"}),
]
GIVEN = ["a|b", "my copy", "1lead", "gone:thing", "taken", "other", "box"]
CASES["names"] += [
    (
        "duplicate to names Maya changes",
        NAMED_COPIES + [("duplicate", ["box"], {"name": name}) for name in GIVEN],
        under("grp", "elsewhere"),
    ),
    (
        "instance to names Maya changes",
        NAMED_COPIES + [("instance", ["box"], {"name": name}) for name in GIVEN],
        under("grp", "elsewhere"),
    ),
]


MADE = [
    ("createNode", ["transform"], {"name": "grp"}),
    ("createNode", ["transform"], {"name": "inner", "parent": "grp"}),
    ("createNode", ["transform"], {"name": "driver"}),
]
MADE_NAMES = ["gone:x", "ns:y", "inner", "driver", "a|b", "1lead", "my name"]


def made(command, args=(), each=None, **flags):
    """A command run once per name of `MADE_NAMES`, on a cleared selection."""
    calls = list(MADE)
    for position, name in enumerate(MADE_NAMES):
        given = dict(flags, name=name)
        words = list(args)
        if each is not None:
            words = each(position)
            node = words[-1].partition(".")[0]
            calls.append(("createNode", ["transform"], {"name": node}))
        calls.append(("select", [], {"clear": True}))
        calls.append((command, words, given))
    return calls


CASES["names"] += [
    ("names of joints", made("joint"), under("grp")),
    ("names of locators", made("spaceLocator"), under("grp")),
    ("names of groups", made("group", empty=True), under("grp")),
    ("names of cubes", made("polyCube", constructionHistory=False), under("grp")),
    ("names of circles", made("circle", constructionHistory=False), under("grp")),
    (
        "names of curves",
        made("curve", point=[(0, 0, 0), (1, 0, 0)], degree=1),
        under("grp"),
    ),
    ("names of sets", made("sets", empty=True), [("ls", [], {"type": "objectSet"})]),
    (
        "names of display layers",
        made("createDisplayLayer", empty=True),
        [("ls", [], {"type": "displayLayer"})],
    ),
    (
        "names of shading nodes",
        made("shadingNode", ["lambert"], asShader=True),
        [("ls", [], {"type": "lambert"})],
    ),
    (
        "names of point constraints",
        made("pointConstraint", each=lambda i: ["driver", "driven%d" % i]),
        [("ls", [], {"type": "pointConstraint", "long": True})],
    ),
    (
        "names of expressions",
        made("expression", string="driver.translateX = 1")[:6],
        [("ls", [], {"type": "expression"})],
    ),
    (
        "primitive creators come first",
        [
            ("polyCube", [], {}),
            ("polyPlane", [], {"name": "floor"}),
            ("circle", [], {}),
        ],
        [("ls", [], {})],
    ),
    (
        "parent with a name twice",
        [
            create("transform", name="one"),
            create("transform", name="two"),
            parent("one", "two", "one"),
        ],
        under("one", "two"),
    ),
    (
        "parent a node under itself only",
        [create("transform", name="one"), parent("one", "one")],
        under("one"),
    ),
    (
        "constrain to a target named twice",
        [
            create("transform", name="one"),
            create("transform", name="two"),
            ("pointConstraint", ["one", "one", "two"], {}),
        ],
        [
            (
                "pointConstraint",
                ["two_pointConstraint1"],
                {"query": True, "targetList": True},
            )
        ],
    ),
    (
        "constrain a node to itself",
        [
            create("transform", name="one"),
            create("transform", name="two"),
            ("pointConstraint", ["one", "two", "one"], {}),
            ("orientConstraint", ["one", "two", "two"], {}),
        ],
        under("one", "two"),
    ),
    (
        "alias the child of a compound",
        [
            create("transform", name="one"),
            create("transform", name="two"),
            create("transform", name="three"),
            ("aliasAttr", ["other", "one.translateZ"], {}),
            ("aliasAttr", ["deep", "two.translate.translateY"], {}),
            ("aliasAttr", ["whole", "three.translate"], {}),
            ("aliasAttr", ["open", "one.renderLayerInfo.renderLayerColor"], {}),
        ],
        [
            ("aliasAttr", ["one"], {"query": True}),
            ("aliasAttr", ["two"], {"query": True}),
            ("aliasAttr", ["three"], {"query": True}),
            ("aliasAttr", ["two.translateY"], {"query": True}),
            ("getAttr", ["two.deep"], {}),
            (
                "keyframe",
                ["one.renderLayerInfo.renderLayerColor"],
                {"query": True, "timeChange": True},
            ),
            ("keyframe", ["one.renderLayerInfo"], {"query": True, "timeChange": True}),
            ("keyframe", ["one.nope"], {"query": True, "timeChange": True}),
        ],
    ),
    (
        "members of a layer by name",
        [
            (
                "createDisplayLayer",
                ["|grpA|cube", "|grpB|cube"],
                {"name": "lay", "noRecurse": True},
            ),
        ],
        [
            ("editDisplayLayerMembers", ["lay"], {"query": True}),
            ("editDisplayLayerMembers", ["lay"], {"query": True, "fullNames": True}),
            ("editDisplayLayerMembers", ["grpA"], {"query": True}),
            ("editDisplayLayerMembers", ["cubeSet"], {"query": True}),
        ],
    ),
]


def limited(name):
    plugs = [name + "." + attribute for attribute in ("translate", "rotate", "scale")]
    return [("getAttr", [plug], {}) for plug in plugs]


LIMITS = [
    create("transform", name="lim"),
    (
        "transformLimits",
        ["lim"],
        {
            "translationX": (-1, 2),
            "enableTranslationX": (True, True),
            "rotationY": (-10, 20),
            "enableRotationY": (False, True),
            "scaleZ": (0.5, 3),
            "enableScaleZ": (True, False),
        },
    ),
]
CASES["names"] += [
    (
        "setAttr within limits",
        LIMITS
        + [
            set_attr("lim.translateX", 50),
            set_attr("lim.rotate", -50, -50, -50),
            set_attr("lim.scale", 0.1, 0.1, 0.1),
        ],
        limited("lim"),
    ),
    (
        "setAttr past a limit that is off",
        LIMITS + [set_attr("lim.rotateY", -50), set_attr("lim.scaleZ", 50)],
        limited("lim"),
    ),
    (
        "move, rotate and scale within limits",
        LIMITS
        + [
            ("move", [50, 50, 50, "lim"], {"relative": True}),
            ("rotate", [50, 50, 50, "lim"], {}),
            ("scale", [0.1, 0.1, 0.1, "lim"], {}),
        ],
        limited("lim"),
    ),
    (
        "xform within limits",
        LIMITS
        + [
            ("xform", ["lim"], {"translation": (-50, 1, 1), "rotation": (0, 90, 0)}),
        ],
        limited("lim"),
    ),
    (
        "xform a matrix within limits",
        LIMITS
        + [
            (
                "xform",
                ["lim"],
                {"matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 50, 5, 6, 1]},
            )
        ],
        limited("lim"),
    ),
]


# Plugs connected in the session, then baked together
CASES["rig"] += [
    (
        "bake plugs connected a moment ago",
        [
            create("transform", name="bakedLead"),
            create("transform", name="bakedFollow"),
            ("setKeyframe", ["bakedLead.translateX"], {"time": 1, "value": 0}),
            ("setKeyframe", ["bakedLead.translateX"], {"time": 3, "value": 4}),
            connect("bakedLead.translateX", "bakedFollow.translateX"),
            connect("bakedLead.translateX", "bakedFollow.translateY"),
            connect("bakedLead.translateX", "bakedFollow.translateZ"),
            (
                "bakeResults",
                ["bakedFollow"],
                {"attribute": ["tx", "ty", "tz"], "time": (1, 3), "simulation": True},
            ),
        ],
        [
            ("listConnections", ["bakedFollow"], {"connections": True, "plugs": True}),
            (
                "keyframe",
                ["bakedFollow.translateY"],
                {"query": True, "valueChange": True},
            ),
            (
                "keyframe",
                ["bakedFollow.translateZ"],
                {"query": True, "timeChange": True},
            ),
            (
                "listConnections",
                ["bakedLead.translateX"],
                {"plugs": True, "source": False},
            ),
        ],
    ),
]


# Parent order and rotation, then the kind, order, rotation and joint orient of the child
WIDE = [
    (0, (0.5, -2.9, 1.3), "transform", 0, (0.7, -6.1, 0.9), None),
    (2, (3.3, 0.4, -1.2), "transform", 4, (1.0, 5.2, -2.6), None),
    (5, (-2.0, 1.1, 2.7), "joint", 1, (0.8, 2.5, -5.5), None),
    (1, (0.3, 3.0, -0.4), "joint", 3, (6.9, 4.5, -3.0), (1.0, -2.0, 0.5)),
    (4, (-3.1, -0.2, 0.6), "transform", 2, (-0.4, 1.7, -1.6), None),
    (3, (2.2, -1.5, 3.4), "joint", 5, (-4.4, 0.2, 2.1), (-0.3, 0.9, 2.8)),
]


def wide():
    calls = []
    for index, (above, turned, kind, order, rotate, orient) in enumerate(WIDE):
        parent, child = "wideParent%d" % index, "wideChild%d" % index
        calls.append(create("transform", name=parent))
        calls.append(set_attr(parent + ".rotateOrder", above))
        calls.append(set_attr(parent + ".rotate", *turned))
        calls.append(create(kind, name=child, parent=parent))
        calls.append(set_attr(child + ".rotateOrder", order))
        calls.append(set_attr(child + ".rotate", *rotate))
        if orient is not None:
            calls.append(set_attr(child + ".jointOrient", *orient))
    return calls


CASES["transforms"] += [
    (
        "world rotation of wide turns",
        wide(),
        [
            (
                "xform",
                ["wideChild%d" % index],
                {"query": True, "rotation": True, "worldSpace": True},
            )
            for index in range(len(WIDE))
        ],
    ),
]


ALIASES = ["1lead", "bad name!", "my name", "a|b", "ns:x", "with.dot", "x[0]", ""]
CASES["names"] += [
    (
        "alias names Maya refuses",
        [create("transform", name="aliased")]
        + [("aliasAttr", [alias, "aliased.translateZ"], {}) for alias in ALIASES]
        + [("aliasAttr", ["fine", "aliased.translateZ"], {})],
        [
            ("aliasAttr", ["aliased"], {"query": True}),
            ("addAttr", ["aliased.fine"], {"query": True, "minValue": True}),
            ("getAttr", ["aliased.fine"], {}),
            ("getAttr", ["aliased.grpB|cube"], {}),
        ],
    ),
    (
        "a namespace under a parent the scene lacks",
        [
            ("namespace", [], {"addNamespace": "inner", "parent": "nope"}),
            ("namespace", [], {"addNamespace": "inner", "parent": ":"}),
            ("namespace", [], {"addNamespace": "x:y:z"}),
        ],
        [("namespaceInfo", [], {"listOnlyNamespaces": True, "recurse": True})],
    ),
    (
        "keys with fixed tangents",
        [
            create("transform", name="keyed"),
            (
                "setKeyframe",
                ["keyed.translateX"],
                {"time": 1, "value": 1, "inTangentType": "fixed"},
            ),
            (
                "setKeyframe",
                ["keyed.translateX"],
                {"time": 2, "value": 1, "outTangentType": "fixed"},
            ),
            ("setKeyframe", ["keyed.rotateY"], {"time": 3, "value": 1}),
            ("setKeyframe", ["keyed.rotateY"], {"time": 5, "value": 2}),
        ],
        [
            ("keyframe", ["keyed.rotate"], {"query": True, "timeChange": True}),
            ("keyframe", ["keyed.rotate"], {"query": True, "valueChange": True}),
            ("keyframe", ["keyed.translate"], {"query": True, "timeChange": True}),
            ("keyTangent", ["keyed.rotate"], {"query": True, "inTangentType": True}),
        ],
    ),
    (
        "primitives named with digits",
        [
            ("polyCube", [], {"name": "o55", "constructionHistory": False}),
            ("polyPlane", [], {"name": "p7", "constructionHistory": False}),
            ("circle", [], {"name": "c12", "constructionHistory": False}),
            ("spaceLocator", [], {"name": "l3"}),
        ],
        under("o55", "p7", "c12", "l3"),
    ),
    (
        "limits on a connected value",
        [
            create("transform", name="leads"),
            create("transform", name="follows"),
            set_attr("leads.translateY", 5),
            connect("leads.translateY", "follows.translateY"),
            (
                "transformLimits",
                ["follows"],
                {"translationY": (-1, 1), "enableTranslationY": (True, True)},
            ),
        ],
        [
            ("getAttr", ["follows.translateY"], {}),
            ("transformLimits", ["follows"], {"query": True, "translationY": True}),
        ],
    ),
]
CASES["queries"] += [
    (
        "components of a shape with a sibling",
        [parent("whole", "block", relative=True)],
        [
            ("sets", ["faceSet"], {"query": True}),
            ("sets", ["vertexSet"], {"query": True}),
            ("listRelatives", ["block"], {"children": True}),
        ],
    ),
]
CASES["rig"] += [
    (
        "deformers on an original shape",
        [
            ("cluster", ["bodyShapeOrig"], {"name": "fine"}),
            ("deltaMush", ["bodyShapeOrig"], {"name": "fine"}),
            ("lattice", ["bodyShapeOrig"], {"name": "fine"}),
            ("cluster", ["bodyShapeOrig"], {"name": "bad name!"}),
            ("cluster", ["bodyShapeOrig"], {"name": "1lead"}),
        ],
        [("ls", [], {"type": ["cluster", "deltaMush", "ffd"]})],
    ),
]


# What a limit does to values that come from a curve or a connection
CASES["names"] += [
    (
        "values a limit bounds as they come",
        LIMITS
        + [
            ("setKeyframe", ["lim.translateX"], {"time": 1, "value": 77}),
            create("transform", name="limLead"),
            set_attr("limLead.scaleZ", 0.1),
            connect("limLead.scaleZ", "lim.scaleZ"),
        ],
        limited("lim")
        + [
            ("keyframe", ["lim.translateX"], {"query": True, "valueChange": True}),
            ("xform", ["lim"], {"query": True, "matrix": True}),
        ],
    ),
    (
        "keys named by an alias",
        [
            create("transform", name="aliasKeyed"),
            ("aliasAttr", ["slide", "aliasKeyed.translateX"], {}),
            ("setKeyframe", ["aliasKeyed.slide"], {"time": 2, "value": 3}),
        ],
        [
            ("keyframe", ["aliasKeyed.slide"], {"query": True, "timeChange": True}),
            (
                "keyframe",
                ["aliasKeyed.translateX"],
                {"query": True, "valueChange": True},
            ),
            ("listConnections", ["aliasKeyed.slide"], {"plugs": True}),
            ("getAttr", ["aliasKeyed.slide"], {"time": 2}),
        ],
    ),
]


# Keys of locked plugs, numbers into bools, names in a namespace
CASES["names"] += [
    (
        "keys of a locked plug",
        [
            create("transform", name="lockKeyed"),
            ("setKeyframe", ["lockKeyed.translateX"], {"time": 1, "value": 1}),
            ("setKeyframe", ["lockKeyed.translateX"], {"time": 5, "value": 2}),
            ("setKeyframe", ["lockKeyed.translateY"], {"time": 3, "value": 4}),
            set_attr("lockKeyed.translateX", lock=True),
        ],
        [
            ("keyframe", ["lockKeyed.translateX"], {"query": True, "timeChange": True}),
            (
                "keyframe",
                ["lockKeyed.translateX"],
                {"query": True, "keyframeCount": True},
            ),
            ("keyframe", ["lockKeyed_translateX"], {"query": True, "timeChange": True}),
            ("keyframe", ["lockKeyed"], {"query": True, "timeChange": True}),
            ("keyframe", ["lockKeyed"], {"query": True, "name": True}),
            (
                "keyTangent",
                ["lockKeyed.translateX"],
                {"query": True, "inTangentType": True},
            ),
            ("findKeyframe", ["lockKeyed.translateX"], {"which": "first"}),
            ("getAttr", ["lockKeyed.translateX"], {"time": 5}),
            ("getAttr", ["lockKeyed.1lead"], {}),
            ("keyframe", ["lockKeyed.a|b"], {"query": True, "timeChange": True}),
        ],
    ),
    (
        "numbers a curve gives a bool",
        [
            create("transform", name="boolA"),
            create("transform", name="boolB"),
            create("transform", name="boolC"),
            create("transform", name="boolD"),
            ("setKeyframe", ["boolA.visibility"], {"time": 10, "value": -0.23}),
            ("setKeyframe", ["boolB.visibility"], {"time": 10, "value": 0.5}),
            ("setKeyframe", ["boolC.visibility"], {"time": 10, "value": -0.9}),
            set_attr("boolD.translateX", 0.4),
            connect("boolD.translateX", "boolA.template"),
            connect("boolD.translateY", "boolB.template"),
        ],
        [
            ("getAttr", ["boolA.visibility"], {}),
            ("getAttr", ["boolB.visibility"], {}),
            ("getAttr", ["boolC.visibility"], {}),
            ("getAttr", ["boolA.template"], {}),
            ("keyframe", ["boolA.visibility"], {"query": True, "valueChange": True}),
        ],
    ),
    (
        "copies and curves of a node in a namespace",
        [
            create("transform", name="ns:spaced"),
            create("locator", name="ns:spacedShape", parent="ns:spaced"),
            ("instance", ["ns:spaced"], {}),
            ("instance", ["ns:spaced"], {}),
            ("duplicate", ["ns:spaced"], {}),
            ("setKeyframe", ["ns:spaced.translateX"], {"time": 1, "value": 1}),
        ],
        [
            ("ls", [], {"type": "animCurve"}),
            ("ls", ["*spaced*"], {"type": "transform"}),
        ],
    ),
    (
        "a rotate order xform cannot change",
        [
            create("transform", name="orderLocked"),
            set_attr("orderLocked.rotate", 10, 20, 30),
            set_attr("orderLocked.rotateOrder", lock=True),
            ("xform", ["orderLocked"], {"rotateOrder": "zxy", "preserve": True}),
            create("transform", name="orderDriven"),
            connect("orderLocked.rotateOrder", "orderDriven.rotateOrder"),
            ("xform", ["orderDriven"], {"rotateOrder": "zxy"}),
            ("aliasAttr", ["world", "orderDriven.worldMatrix"], {}),
        ],
        [
            ("getAttr", ["orderLocked.rotateOrder"], {}),
            ("getAttr", ["orderLocked.rotate"], {}),
            ("getAttr", ["orderDriven.rotateOrder"], {}),
            ("aliasAttr", ["orderDriven"], {"query": True}),
        ],
    ),
]


# A constraint that keeps its offset under an offset parent matrix
CASES["transforms"] += [
    (
        "constrain a node with an offset parent matrix",
        [("parentConstraint", ["kid", "offset"], {"maintainOffset": True})],
        [
            ("getAttr", ["offset.translate"], {}),
            ("getAttr", ["offset.rotate"], {}),
            ("xform", ["offset"], {"query": True, "matrix": True, "worldSpace": True}),
        ],
    ),
]
CASES["names"] += [
    (
        "key the value a plug has now",
        [
            create("transform", name="keyNow"),
            ("setKeyframe", ["keyNow.translateX"], {"time": 1, "value": 1}),
            ("setKeyframe", ["keyNow.translateX"], {"time": 5, "value": 2}),
            ("currentTime", [5], {}),
            ("setKeyframe", ["keyNow.translateX"], {"time": 0}),
            ("setKeyframe", ["keyNow.translateX"], {"time": 3, "insert": True}),
        ],
        [
            ("keyframe", ["keyNow.translateX"], {"query": True, "timeChange": True}),
            ("keyframe", ["keyNow.translateX"], {"query": True, "valueChange": True}),
        ],
    ),
]


# Rotations of constraints and of edits with wide turns, sheared parents and rotate orders


def turned(name, rotate, order=0, parent=None, **more):
    """A transform with a rotate order and wide angles, in radians."""
    flags = {"name": name}
    if parent is not None:
        flags["parent"] = parent
    calls = [create("transform", **flags), set_attr(name + ".rotateOrder", order)]
    calls.append(set_attr(name + ".rotate", *rotate))
    for attribute, values in sorted(more.items()):
        calls.append(set_attr(name + "." + attribute, *values))
    return calls


def rotations(*names):
    calls = []
    for name in names:
        calls.append(("getAttr", [name + ".rotate"], {}))
        calls.append(
            ("xform", [name], {"query": True, "matrix": True, "worldSpace": True})
        )
    return calls


WIDE_TARGETS = (
    turned("wideGoal", (2.6, -1.9, 4.1), 3, translate=(1, 2, 3))
    + turned("wideOther", (-3.0, 0.4, 1.2), 5, translate=(-2, 0, 1))
    + turned("wideBase", (0.7, 2.9, -1.1), 1)
)
SHEARED = (
    turned(
        "shearHold", (0.5, -0.9, 0.3), 0, scale=(1.5, 0.6, 2.0), shear=(0.2, -0.3, 0.1)
    )
    + turned("shearGoal", (1.9, 0.4, -2.2), 2, "shearHold", translate=(1, 0, 2))
    + turned(
        "shearBase",
        (-0.6, 1.2, 0.8),
        0,
        scale=(0.7, 1.8, 1.1),
        shear=(-0.25, 0.15, 0.3),
    )
)
CASES["transforms"] += [
    (
        "orient to a wide turn in a rotate order",
        WIDE_TARGETS
        + turned("wideDriven", (0.3, -0.2, 0.5), 4, "wideBase")
        + [("orientConstraint", ["wideGoal", "wideDriven"], {})],
        rotations("wideDriven"),
    ),
    (
        "orient keeping an offset in a rotate order",
        WIDE_TARGETS
        + turned("wideDriven", (0.3, -0.2, 0.5), 4, "wideBase")
        + [("orientConstraint", ["wideGoal", "wideDriven"], {"maintainOffset": True})],
        rotations("wideDriven")
        + [("getAttr", ["wideDriven_orientConstraint1.offset"], {})],
    ),
    (
        "parent constrain keeping an offset in a rotate order",
        WIDE_TARGETS
        + turned("wideDriven", (0.3, -0.2, 0.5), 2, "wideBase", translate=(3, 1, -2))
        + [("parentConstraint", ["wideGoal", "wideDriven"], {"maintainOffset": True})],
        rotations("wideDriven")
        + [
            (
                "getAttr",
                ["wideDriven_parentConstraint1.target[0].targetOffsetRotate"],
                {},
            ),
            (
                "getAttr",
                ["wideDriven_parentConstraint1.target[0].targetOffsetTranslate"],
                {},
            ),
        ],
    ),
    (
        "orient to two targets turned far apart",
        WIDE_TARGETS
        + turned("wideDriven", (0.3, -0.2, 0.5), 0, "wideBase")
        + [
            ("orientConstraint", ["wideGoal", "wideDriven"], {"weight": 1.0}),
            ("orientConstraint", ["wideOther", "wideDriven"], {"weight": 0.4}),
        ],
        rotations("wideDriven"),
    ),
    (
        "constrain between sheared parents",
        SHEARED
        + turned("shearDriven", (0.2, 0.1, -0.4), 0, "shearBase", translate=(1, 1, 1))
        + turned("shearOther", (0.2, 0.1, -0.4), 3, "shearBase", translate=(2, 0, 1))
        + [
            ("parentConstraint", ["shearGoal", "shearDriven"], {}),
            ("orientConstraint", ["shearGoal", "shearOther"], {"maintainOffset": True}),
        ],
        rotations("shearDriven", "shearOther")
        + [("getAttr", ["shearOther_orientConstraint1.offset"], {})],
    ),
    (
        "constrain a sheared child keeping its offset",
        SHEARED
        + turned("shearDriven", (0.2, 0.1, -0.4), 1, "shearBase", translate=(1, 1, 1))
        + [
            ("parentConstraint", ["shearGoal", "shearDriven"], {"maintainOffset": True})
        ],
        rotations("shearDriven")
        + [
            (
                "getAttr",
                ["shearDriven_parentConstraint1.target[0].targetOffsetRotate"],
                {},
            )
        ],
    ),
    (
        "turn by a matrix and by angles past a half turn",
        turned("wideBase", (0.7, 2.9, -1.1), 1)
        + turned("byMatrix", (2.8, -2.6, 3.0), 2, "wideBase")
        + turned("byWorldMatrix", (2.8, -2.6, 3.0), 4, "wideBase")
        + turned("byRelative", (2.8, -2.6, 3.0), 3, "wideBase")
        + turned("byObject", (2.8, -2.6, 3.0), 5, "wideBase")
        + turned("byXform", (2.8, -2.6, 3.0), 1, "wideBase")
        + turned("byWorld", (2.8, -2.6, 3.0), 2, "wideBase")
        + turned("byAbsolute", (2.8, -2.6, 3.0), 0, "wideBase")
        + [
            (
                "xform",
                ["byMatrix"],
                {"matrix": [0, 0, -1, 0, 0, -1, 0, 0, -1, 0, 0, 0, 1, 2, 3, 1]},
            ),
            (
                "xform",
                ["byWorldMatrix"],
                {
                    "matrix": [0, 0, -1, 0, 0, -1, 0, 0, -1, 0, 0, 0, 1, 2, 3, 1],
                    "worldSpace": True,
                },
            ),
            ("rotate", [2.5, -2.0, 1.5, "byRelative"], {"relative": True}),
            (
                "rotate",
                [2.5, -2.0, 1.5, "byObject"],
                {"relative": True, "objectSpace": True},
            ),
            ("xform", ["byXform"], {"rotation": (2.5, -2.0, 1.5), "relative": True}),
            ("rotate", [2.5, -2.0, 1.5, "byWorld"], {"worldSpace": True}),
            ("xform", ["byAbsolute"], {"rotation": (5.5, -4.0, 0.5)}),
        ],
        [
            ("getAttr", [name + ".rotate"], {})
            for name in (
                "byMatrix",
                "byWorldMatrix",
                "byRelative",
                "byObject",
                "byXform",
                "byWorld",
                "byAbsolute",
            )
        ],
    ),
    (
        "change the rotate order of a wide turn",
        turned("orderSame", (2.8, -2.6, 3.0), 2)
        + turned("orderNew", (2.8, -2.6, 3.0), 2)
        + turned("orderParent", (0.7, 2.9, -1.1), 1)
        + turned("orderMoved", (2.8, -2.6, 3.0), 4)
        + [
            ("xform", ["orderSame"], {"rotateOrder": "zxy", "preserve": True}),
            ("xform", ["orderNew"], {"rotateOrder": "yzx", "preserve": True}),
            parent("orderMoved", "orderParent"),
        ],
        [
            ("getAttr", [name + ".rotate"], {})
            for name in ("orderSame", "orderNew", "orderMoved")
        ],
    ),
]
CASES["names"] += [
    (
        "keys of a node with several curves",
        [
            create("transform", name="manyKeys"),
            ("setKeyframe", ["manyKeys.rotateY"], {"time": 3, "value": 1}),
            ("setKeyframe", ["manyKeys.rotateX"], {"time": 7, "value": 2}),
            ("setKeyframe", ["manyKeys.rotateX"], {"time": 1, "value": 2}),
            ("setKeyframe", ["manyKeys.translateZ"], {"time": 5, "value": 2}),
            ("setKeyframe", ["manyKeys.visibility"], {"time": 9, "value": 1}),
            add("manyKeys", longName="zed", keyable=True),
            add("manyKeys", longName="abc", keyable=True),
            ("setKeyframe", ["manyKeys.zed"], {"time": 11, "value": 1}),
            ("setKeyframe", ["manyKeys.abc"], {"time": 13, "value": 1}),
            ("setKeyframe", ["manyKeys.scaleX"], {"time": 15, "value": 1}),
        ],
        [
            ("keyframe", ["manyKeys"], {"query": True, "timeChange": True}),
            ("keyframe", ["manyKeys"], {"query": True, "name": True}),
            ("keyframe", ["manyKeys"], {"query": True, "keyframeCount": True}),
            ("keyframe", ["manyKeys.rotate"], {"query": True, "timeChange": True}),
            ("keyTangent", ["manyKeys"], {"query": True, "inTangentType": True}),
            ("findKeyframe", ["manyKeys"], {"which": "first"}),
            ("findKeyframe", ["manyKeys"], {"which": "last"}),
        ],
    ),
    (
        "a joint under what is selected",
        [
            create("transform", name="jointHome"),
            set_attr("jointHome.translate", 1, 2, 3),
            set_attr("jointHome.rotate", 0, 90, 0),
            set_attr("jointHome.scale", 2, 2, 2),
            create("locator", name="jointLocShape", parent="jointHome"),
            select("jointHome"),
            ("joint", [], {"name": "underTransform", "position": (4, 2, 3)}),
            select("jointLocShape"),
            ("joint", [], {"name": "underShape"}),
            select("cubeSet", noExpand=True),
            ("joint", [], {"name": "withSet"}),
            select("jointHome", "grpA"),
            ("joint", [], {"name": "withTwo"}),
        ],
        under("jointHome")
        + [
            ("ls", ["underTransform", "underShape", "withSet"], {"long": True}),
            ("xform", ["underTransform"], {"query": True, "translation": True}),
            (
                "listConnections",
                ["underTransform"],
                {"connections": True, "plugs": True},
            ),
            ("getAttr", ["underTransform.jointOrient"], {}),
        ],
    ),
]
CASES["queries"] += [
    (
        "set a proxy attribute within its limits",
        [
            add("direct", longName="mirror", proxy="shown.ranged"),
            set_attr("direct.mirror", 0.015),
        ],
        [
            ("getAttr", ["direct.mirror"], {}),
            ("getAttr", ["shown.ranged"], {}),
            ("listConnections", ["shown.ranged"], {"connections": True, "plugs": True}),
        ],
    ),
]


# Nodes in animation layers deleted, and targets added to a constraint
CASES["layers"] += [
    (
        "delete a node animation layers drive",
        [("delete", ["box"], {})],
        [
            ("ls", [], {"type": "animCurve"}),
            ("ls", [], {"type": "animLayer"}),
            ("ls", ["box*"], {}),
        ],
    ),
]
CASES["names"] += [
    (
        "constrain a node again to add a target",
        [
            create("transform", name="firstGoal"),
            set_attr("firstGoal.translate", 1, 2, 3),
            create("transform", name="secondGoal"),
            set_attr("secondGoal.translate", 5, 0, 0),
            create("transform", name="thirdGoal"),
            set_attr("thirdGoal.translate", 0, 0, 9),
            create("transform", name="twice"),
            ("pointConstraint", ["firstGoal", "twice"], {}),
            ("pointConstraint", ["secondGoal", "twice"], {"weight": 0.5}),
            ("pointConstraint", ["thirdGoal", "twice_pointConstraint1"], {}),
        ],
        [
            (
                "pointConstraint",
                ["twice_pointConstraint1"],
                {"query": True, "targetList": True},
            ),
            (
                "pointConstraint",
                ["twice_pointConstraint1"],
                {"query": True, "weightAliasList": True},
            ),
            ("getAttr", ["twice.translate"], {}),
            ("getAttr", ["twice_pointConstraint1.restTranslate"], {}),
            ("ls", [], {"type": "constraint"}),
            ("listAttr", ["twice_pointConstraint1"], {"userDefined": True}),
        ],
    ),
]


def where(*names):
    """Where transforms are, in their parent and in the world."""
    calls = []
    for name in names:
        for flag in ("translation", "rotation", "scale"):
            calls.append(("xform", [name], {"query": True, flag: True}))
            calls.append(
                ("xform", [name], {"query": True, "worldSpace": True, flag: True})
            )
        calls.append(("xform", [name], {"query": True, "matrix": True}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "matrix": True})
        )
    return calls


def drives(*plugs):
    """What drives plugs and their values at a few times."""
    calls = []
    for name in plugs:
        calls.append(("listConnections", [name], {"source": True, "plugs": True}))
        calls.append(("getAttr", [name], {}))
        for time in (2.0, 9.5, 21.0):
            calls.append(("getAttr", [name], {"time": time}))
    return calls


SELECTED_KEYS = [
    (
        "keyframe",
        ["splineCurve"],
        {"query": True, "selected": True, "valueChange": True},
    ),
    (
        "keyframe",
        ["splineCurve"],
        {"query": True, "selected": True, "indexValue": True},
    ),
    (
        "keyframe",
        ["splineCurve"],
        {"query": True, "selected": True, "timeChange": True},
    ),
    (
        "keyframe",
        ["splineCurve"],
        {"query": True, "selected": True, "keyframeCount": True},
    ),
    ("keyframe", ["splineCurve"], {"query": True, "selected": True}),
    ("keyframe", ["spline"], {"query": True, "selected": True, "name": True}),
    ("keyframe", [], {"query": True, "selected": True, "name": True}),
    ("keyframe", [], {"query": True, "selected": True, "valueChange": True}),
    ("keyframe", [], {"query": True, "selected": True}),
    ("keyframe", [], {"query": True, "name": True}),
    ("keyframe", [], {"query": True, "keyframeCount": True}),
    ("keyTangent", [], {"query": True, "global": True, "inTangentType": True}),
    ("keyTangent", [], {"query": True, "global": True, "outTangentType": True}),
    ("keyTangent", [], {"query": True, "global": True, "weightedTangents": True}),
    ("findKeyframe", ["splineCurve"], {"time": (3,), "which": "next"}),
    ("findKeyframe", ["splineCurve"], {"time": (3, 3), "which": "previous"}),
    ("findKeyframe", ["splineCurve"], {"time": (5, 5), "which": "next"}),
    ("findKeyframe", ["splineCurve"], {"time": (5, 5), "which": "previous"}),
    ("findKeyframe", ["spline"], {"time": (100,), "which": "next"}),
    ("findKeyframe", ["spline"], {"time": (-100,), "which": "previous"}),
    ("findKeyframe", ["spline"], {"time": (3,), "which": "first"}),
    ("findKeyframe", ["spline"], {"curve": True, "attribute": "translateX"}),
    ("findKeyframe", ["spline"], {"curve": True}),
    ("findKeyframe", ["spline"], {"curve": True, "attribute": "translateY"}),
    ("findKeyframe", ["single"], {"curve": True}),
]


def keyed_flag(*calls):
    """A visibility keyed twice and a call or more on its curve."""
    made = [
        ("setKeyframe", ["spline.visibility"], {"time": 1, "value": 1}),
        ("setKeyframe", ["spline.visibility"], {"time": 5, "value": 0}),
        ("setKeyframe", ["spline.visibility"], {"time": 9, "value": 1}),
    ]
    return made + list(calls)


AUTO = {"inTangentType": "auto", "outTangentType": "auto"}
SPLINE = {"inTangentType": "spline", "outTangentType": "spline"}
CASES["curves"] += [
    ("ask for the selected keys", [], SELECTED_KEYS),
    (
        "move the selected keys with none selected",
        [
            (
                "keyframe",
                [],
                {"animation": "keys", "absolute": True, "valueChange": 0.0},
            ),
            (
                "keyframe",
                [],
                {
                    "animation": "keys",
                    "option": "over",
                    "relative": True,
                    "timeChange": 2.0,
                },
            ),
            ("keyframe", [], {"absolute": True, "option": "over", "time": (3.01,)}),
            (
                "keyframe",
                ["splineCurve"],
                {"animation": "keys", "absolute": True, "valueChange": 0.0},
            ),
        ],
        keys("splineCurve"),
    ),
    (
        "move the keys of objects by animation",
        [
            (
                "keyframe",
                ["splineCurve"],
                {"animation": "objects", "relative": True, "valueChange": 1.0},
            ),
            (
                "keyframe",
                ["linearCurve"],
                {"animation": "keysOrObjects", "relative": True, "valueChange": 1.0},
            ),
        ],
        keys("splineCurve", "linearCurve"),
    ),
    (
        "move every key over by option",
        [
            (
                "keyframe",
                ["splineCurve"],
                {"option": "over", "relative": True, "timeChange": 1.5},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "move a key over the next by option",
        [
            (
                "keyframe",
                ["splineCurve"],
                {
                    "option": "over",
                    "relative": True,
                    "timeChange": 7.0,
                    "index": (0, 0),
                },
            )
        ],
        keys("splineCurve"),
    ),
    (
        "cut a key with no clear",
        [("cutKey", ["splineCurve"], {"time": (5, 5), "option": "keys"})],
        keys("splineCurve"),
    ),
    (
        "cut the keys of a plug with no clear",
        [("cutKey", ["spline.translateX"], {"option": "keys"})],
        keys("linearCurve") + drives("spline.translateX"),
    ),
    (
        "cut a curve with no flag",
        [("cutKey", ["linearCurve"], {})],
        keys("splineCurve") + drives("linear.translateX"),
    ),
    (
        "cut a curve by option",
        [("cutKey", ["linearCurve"], {"option": "curve"})],
        keys("splineCurve") + drives("linear.translateX"),
    ),
    (
        "cut a range by option curve",
        [("cutKey", ["splineCurve"], {"time": (2, 6), "option": "curve"})],
        keys("splineCurve"),
    ),
    (
        "cut with ranges as text",
        [
            ("cutKey", ["splineCurve"], {"time": (":4",), "option": "keys"}),
            ("cutKey", ["linearCurve"], {"time": ("6:",), "option": "keys"}),
        ],
        keys("splineCurve", "linearCurve"),
    ),
    (
        "cut the keys of the selection with none",
        [("cutKey", [], {"time": (":4",), "option": "keys"})],
        keys("splineCurve"),
    ),
    (
        "cut the keys of the selection",
        [
            ("select", ["spline", "linear"], {}),
            ("cutKey", [], {"time": (":4",), "option": "keys"}),
        ],
        keys("splineCurve", "linearCurve"),
    ),
    (
        "set the tangents of a flag",
        keyed_flag(("keyTangent", ["spline.visibility"], AUTO)),
        keys("spline.visibility"),
    ),
    (
        "set the tangents of a flag but its steps",
        keyed_flag(
            ("keyTangent", ["spline.visibility"], dict(AUTO, stepAttributes=False))
        ),
        keys("spline.visibility"),
    ),
    (
        "set the tangents of a flag and its steps",
        keyed_flag(
            ("keyTangent", ["spline.visibility"], dict(SPLINE, stepAttributes=True))
        ),
        keys("spline.visibility"),
    ),
    (
        "set the tangents of a flag's curve but its steps",
        keyed_flag(
            ("keyTangent", ["spline_visibility"], dict(SPLINE, stepAttributes=False))
        ),
        keys("spline.visibility"),
    ),
    (
        "set tangents but steps on a curve of numbers",
        [
            ("keyTangent", ["splineCurve"], dict(AUTO, stepAttributes=False)),
            (
                "keyTangent",
                ["linearCurve"],
                dict(SPLINE, stepAttributes=False, index=(1,)),
            ),
            ("keyTangent", ["stepCurve"], dict(AUTO, stepAttributes=False)),
            ("keyTangent", ["flatCurve"], dict(SPLINE, stepAttributes=True)),
        ],
        keys("splineCurve", "linearCurve", "stepCurve", "flatCurve"),
    ),
    (
        "set tangents but steps with none selected",
        [("keyTangent", [], dict(AUTO, stepAttributes=False))],
        keys("splineCurve"),
    ),
    (
        "set tangents but steps on the selection",
        [
            ("select", ["spline"], {}),
            ("keyTangent", [], dict(SPLINE, stepAttributes=False)),
        ],
        keys("splineCurve"),
    ),
    (
        "set the tangents of objects by animation",
        [
            (
                "keyTangent",
                ["splineCurve"],
                {
                    "inTangentType": "linear",
                    "outTangentType": "linear",
                    "animation": "objects",
                },
            ),
            (
                "keyTangent",
                ["flatCurve"],
                {"edit": True, "weightedTangents": True, "animation": "objects"},
            ),
            (
                "keyTangent",
                ["linearCurve"],
                {
                    "inTangentType": "flat",
                    "outTangentType": "flat",
                    "animation": "keys",
                },
            ),
        ],
        keys("splineCurve", "flatCurve", "linearCurve"),
    ),
    (
        "change the tangents new keys take",
        [
            (
                "keyTangent",
                [],
                {"global": True, "inTangentType": "linear", "outTangentType": "step"},
            ),
            ("setKeyframe", ["spline.translateY"], {"time": 3, "value": 2.0}),
            ("setKeyframe", ["spline.translateY"], {"time": 8, "value": 5.0}),
        ],
        keys("spline.translateY")
        + [
            ("keyTangent", [], {"query": True, "global": True, "inTangentType": True}),
            ("keyTangent", [], {"query": True, "global": True, "outTangentType": True}),
        ],
    ),
]

EVERY_SET = [
    ("listSets", [], {"allSets": True}),
    ("listSets", [], {"allSets": True, "type": 1}),
    ("listSets", [], {"allSets": True, "type": 2}),
    ("listSets", [], {"allSets": True, "extendToShape": True}),
]
RELATIVE = [
    ("namespace", [], {"query": True, "relativeNames": True}),
    ("ls", [], {"type": "transform"}),
    ("ls", [], {"type": "transform", "long": True}),
    ("namespaceInfo", [], {"currentNamespace": True}),
]
CASES["names"] += [
    (
        "list every set",
        [],
        EVERY_SET + [("listSets", [], {"object": "ns:target", "type": 2})],
    ),
    ("ask for relative names", [], RELATIVE),
    (
        "turn relative names off",
        [("namespace", [], {"relativeNames": False})],
        RELATIVE,
    ),
    (
        "turn relative names on",
        [("namespace", [], {"relativeNames": True})],
        RELATIVE,
    ),
    (
        "turn relative names on in a namespace",
        [
            ("namespace", [], {"setNamespace": "ns"}),
            ("namespace", [], {"relativeNames": True}),
        ],
        RELATIVE
        + [
            ("ls", ["target"], {}),
            ("ls", ["ns:target"], {}),
            ("ls", [":ns:target"], {}),
        ],
    ),
]
CASES["queries"] += [
    (
        "list every set of the queries",
        [],
        EVERY_SET
        + [
            ("listSets", [], {"object": "block", "type": 1}),
            ("listSets", [], {"object": "block", "type": 2}),
            ("listSets", [], {"object": "blockShape", "type": 2}),
            ("listSets", [], {"object": "block", "extendToShape": True}),
        ],
    ),
]
CASES["rig"] += [
    (
        "list every set of the rig",
        [],
        EVERY_SET
        + [
            ("blendShape", ["blobShapes"], {"query": True, "geometry": True}),
            ("blendShape", ["blobShapes"], {"query": True, "target": True}),
            ("listSets", [], {"object": "body", "type": 2}),
            ("listSets", [], {"object": "bodyShape", "type": 2}),
            ("listSets", [], {"object": "bodyShape", "type": 1}),
        ],
    ),
]
CUBE_BOXES = [
    ("polyEvaluate", ["plainCube"], {"boundingBox": True}),
    ("polyEvaluate", ["plainCube"], {"boundingBox": True, "accurateEvaluation": True}),
    (
        "polyEvaluate",
        ["tweaked", "plainCube"],
        {"boundingBox": True, "accurateEvaluation": True},
    ),
    ("polyEvaluate", ["plainCube"], {"accurateEvaluation": True, "worldArea": True}),
    ("polyEvaluate", ["plainCube"], {"worldArea": True}),
    ("polyEvaluate", ["tweaked"], {"accurateEvaluation": True, "area": True}),
]
CASES["points"] += [
    ("measure boxes exactly", [], CUBE_BOXES),
    (
        "scale a node in the world about a pivot",
        [
            (
                "scale",
                [2.0, 2.0, 2.0, "plainCube"],
                {"relative": True, "worldSpace": True, "pivot": (1.0, 2.0, 3.0)},
            )
        ],
        where("plainCube") + pivots("plainCube"),
    ),
    (
        "scale a node in the world",
        [("scale", [1.5, 2.0, 0.5, "tweaked"], {"relative": True, "worldSpace": True})],
        where("tweaked") + pivots("tweaked"),
    ),
    (
        "scale the points of a curve in the world",
        [
            (
                "scale",
                [1.2, 1.2, 1.2, "wavy.cp[*]"],
                {"relative": True, "worldSpace": True},
            )
        ],
        CURVE_POINTS + where("wavy"),
    ),
    (
        "center the pivots of a curve on its points",
        [("xform", ["wavy"], {"centerPivotsOnComponents": True})],
        pivots("wavy") + where("wavy"),
    ),
    (
        "center the pivots of a mesh on its points",
        [("xform", ["tweaked"], {"centerPivotsOnComponents": True})],
        pivots("tweaked") + where("tweaked"),
    ),
]


LINEAR_BOTH = {"inTangentType": "linear", "outTangentType": "linear"}
CASES["curves"] += [
    (
        "set tangents to the type they have",
        [("keyTangent", ["splineCurve"], dict(SPLINE))],
        keys("splineCurve"),
    ),
    (
        "set tangents on the selection",
        [("select", ["spline"], {}), ("keyTangent", [], dict(LINEAR_BOTH))],
        keys("splineCurve"),
    ),
    (
        "set tangents on the selection but its steps",
        [
            ("select", ["spline"], {}),
            ("keyTangent", [], dict(LINEAR_BOTH, stepAttributes=False)),
        ],
        keys("splineCurve"),
    ),
    (
        "set tangents on a curve selected",
        [("select", ["splineCurve"], {}), ("keyTangent", [], dict(LINEAR_BOTH))],
        keys("splineCurve"),
    ),
    (
        "set the tangents of a choice but its steps",
        [
            ("setKeyframe", ["spline.rotateOrder"], {"time": 1, "value": 1}),
            ("setKeyframe", ["spline.rotateOrder"], {"time": 5, "value": 3}),
            ("keyTangent", ["spline.rotateOrder"], dict(SPLINE, stepAttributes=False)),
        ],
        keys("spline.rotateOrder"),
    ),
    (
        "set the tangents of a choice",
        [
            ("setKeyframe", ["spline.rotateOrder"], {"time": 1, "value": 1}),
            ("setKeyframe", ["spline.rotateOrder"], {"time": 5, "value": 3}),
            ("keyTangent", ["spline.rotateOrder"], dict(SPLINE)),
        ],
        keys("spline.rotateOrder"),
    ),
    (
        "change the value of a key of a linear curve",
        [
            (
                "keyframe",
                ["linearCurve"],
                {"index": (2, 2), "relative": True, "valueChange": 1.0},
            )
        ],
        keys("linearCurve"),
    ),
    (
        "key over a key of a linear curve",
        [("setKeyframe", ["linear.translateX"], {"time": 9, "value": 7.0})],
        keys("linearCurve"),
    ),
]


SESSION_PREFS = [
    ("help", [], {"query": True, "popupMode": True}),
    ("displayPref", [], {"query": True, "materialLoadingMode": True}),
    ("editRenderLayerGlobals", [], {"query": True, "currentRenderLayer": True}),
    ("ls", [], {"hilite": True}),
]
HILITED = [("ls", [], {"hilite": True}), ("ls", [], {"selection": True})]
COLOURS = [
    ("colorManagementPrefs", [], {"query": True, "cmEnabled": True}),
    ("colorManagementPrefs", [], {"query": True, "configFilePath": True}),
    ("colorManagementPrefs", [], {"query": True, "cmConfigFileEnabled": True}),
    ("colorManagementPrefs", [], {"query": True, "viewTransformName": True}),
    ("colorManagementPrefs", [], {"query": True, "renderingSpaceName": True}),
    ("colorManagementPrefs", [], {"query": True, "outputTransformEnabled": True}),
    ("colorManagementPrefs", [], {"query": True, "outputTransformName": True}),
    ("colorManagementPrefs", [], {"query": True, "displayName": True}),
    ("colorManagementPrefs", [], {"query": True, "viewName": True}),
    ("ls", [], {"type": "colorManagementGlobals"}),
    ("getAttr", ["defaultColorMgtGlobals.cmEnabled"], {}),
    ("getAttr", ["defaultColorMgtGlobals.configFileEnabled"], {}),
    ("getAttr", ["defaultColorMgtGlobals.configFilePath"], {}),
    ("getAttr", ["defaultColorMgtGlobals.viewTransformName"], {}),
    ("getAttr", ["defaultColorMgtGlobals.workingSpaceName"], {}),
    ("getAttr", ["defaultColorMgtGlobals.outputTransformEnabled"], {}),
    ("getAttr", ["defaultColorMgtGlobals.outputTransformName"], {}),
    ("getAttr", ["defaultColorMgtGlobals.displayName"], {}),
    ("getAttr", ["defaultColorMgtGlobals.viewName"], {}),
]
CASES["names"] += [
    ("ask the session for its preferences", [], SESSION_PREFS),
    (
        "set the preferences of the session",
        [
            ("help", [], {"popupMode": True}),
            ("displayPref", [], {"materialLoadingMode": "immediate"}),
            (
                "editRenderLayerGlobals",
                [],
                {"currentRenderLayer": "defaultRenderLayer"},
            ),
        ],
        SESSION_PREFS,
    ),
    (
        "load materials in parallel",
        [("displayPref", [], {"materialLoadingMode": "parallel"})],
        SESSION_PREFS,
    ),
    (
        "load materials in a mode Maya lacks",
        [("displayPref", [], {"materialLoadingMode": "sometimes"})],
        # The mode an earlier case left is not asked for
        SESSION_PREFS[:1] + SESSION_PREFS[2:],
    ),
    (
        "make a missing render layer current",
        [("editRenderLayerGlobals", [], {"currentRenderLayer": "nope"})],
        SESSION_PREFS[:1] + SESSION_PREFS[2:],
    ),
    ("hilite a node", [("hilite", ["grpA"], {})], HILITED),
    (
        "hilite another node in place",
        [("hilite", ["grpA"], {}), ("hilite", ["grpB"], {"replace": True})],
        HILITED,
    ),
    (
        "hilite two nodes then drop one",
        [("hilite", ["grpA", "grpB"], {}), ("hilite", ["grpA"], {"unHilite": True})],
        HILITED,
    ),
    (
        "toggle the hilite of nodes",
        [("hilite", ["grpA"], {}), ("hilite", ["grpA", "grpB"], {"toggle": True})],
        HILITED,
    ),
    (
        "hilite the selection",
        [("select", ["grpB"], {}), ("hilite", [], {})],
        HILITED,
    ),
    ("hilite with nothing selected", [("hilite", [], {})], HILITED),
    ("hilite a missing node", [("hilite", ["nope"], {})], HILITED),
    ("hilite a shape", [("hilite", ["|grpA|cube|cubeShape"], {})], HILITED),
    (
        "hilite a node twice",
        [("hilite", ["grpA"], {}), ("hilite", ["grpB"], {}), ("hilite", ["grpA"], {})],
        HILITED,
    ),
    ("ask how colours are managed", [], COLOURS),
    (
        "turn colour management off",
        [("colorManagementPrefs", [], {"edit": True, "cmEnabled": False})],
        COLOURS,
    ),
    (
        "turn the output transform on",
        [("colorManagementPrefs", [], {"edit": True, "outputTransformEnabled": True})],
        COLOURS,
    ),
    (
        "name the colour spaces",
        [
            (
                "colorManagementPrefs",
                [],
                {"edit": True, "renderingSpaceName": "ACEScg"},
            ),
            ("colorManagementPrefs", [], {"edit": True, "viewTransformName": "Raw"}),
        ],
        COLOURS,
    ),
    (
        "name a colour space Maya lacks",
        [("colorManagementPrefs", [], {"edit": True, "renderingSpaceName": "nope"})],
        COLOURS,
    ),
    (
        "point at no colour configuration",
        [("colorManagementPrefs", [], {"edit": True, "configFilePath": ""})],
        COLOURS,
    ),
]


def smooth(*shapes):
    """How meshes are smoothed for display."""
    calls = []
    for shape in shapes:
        for attribute in (
            "displaySmoothMesh",
            "smoothLevel",
            "useSmoothPreviewForRender",
            "renderSmoothLevel",
        ):
            calls.append(("getAttr", ["%s.%s" % (shape, attribute)], {}))
        calls.append(
            ("displaySmoothness", [shape], {"query": True, "polygonObject": True})
        )
    return calls


FINE = {
    "divisionsU": 3,
    "divisionsV": 3,
    "pointsWire": 16,
    "pointsShaded": 4,
    "polygonObject": 3,
}
CASES["points"] += [
    ("ask how meshes are smoothed", [], smooth("plainCubeShape", "tweakedShape")),
    (
        "smooth a mesh for display",
        [("displaySmoothness", ["plainCube"], {"polygonObject": 3})],
        smooth("plainCubeShape", "tweakedShape"),
    ),
    (
        "smooth meshes for display with every flag",
        [("displaySmoothness", ["plainCube", "tweaked"], dict(FINE))],
        smooth("plainCubeShape", "tweakedShape"),
    ),
    (
        "smooth then rough a mesh",
        [
            ("displaySmoothness", ["plainCubeShape"], {"polygonObject": 3}),
            ("displaySmoothness", ["plainCubeShape"], {"polygonObject": 1}),
        ],
        smooth("plainCubeShape"),
    ),
    (
        "smooth a mesh halfway",
        [("displaySmoothness", ["plainCube"], {"polygonObject": 2})],
        smooth("plainCubeShape"),
    ),
    (
        "smooth the selection for display",
        [("select", ["tweaked"], {}), ("displaySmoothness", [], {"polygonObject": 3})],
        smooth("plainCubeShape", "tweakedShape"),
    ),
    (
        "smooth with nothing selected",
        [("displaySmoothness", [], {"polygonObject": 3})],
        smooth("plainCubeShape"),
    ),
    (
        "smooth the meshes of a group",
        [("displaySmoothness", ["cubes"], dict(FINE))],
        smooth("inAShape", "inBShape", "plainCubeShape"),
    ),
    (
        "smooth a curve for display",
        [("displaySmoothness", ["wavy"], dict(FINE))],
        smooth("plainCubeShape"),
    ),
    (
        "smooth a missing node",
        [("displaySmoothness", ["nope"], {"polygonObject": 3})],
        smooth("plainCubeShape"),
    ),
]


SKIN_SMOOTH = [
    ("getAttr", ["skinnedShape.displaySmoothMesh"], {}),
    ("getAttr", ["skinnedShapeOrig.displaySmoothMesh"], {}),
    ("getAttr", ["hiddenShape.displaySmoothMesh"], {}),
]
CASES["points"] += [
    (
        "smooth a skinned mesh for display",
        [("displaySmoothness", ["skinned", "hidden"], {"polygonObject": 3})],
        SKIN_SMOOTH,
    ),
    (
        "smooth the first shape of a skinned mesh",
        [("displaySmoothness", ["skinnedShapeOrig"], {"polygonObject": 2})],
        SKIN_SMOOTH,
    ),
    (
        "smooth a mesh past fine",
        [
            ("displaySmoothness", ["plainCube"], {"polygonObject": 4}),
            ("displaySmoothness", ["tweaked"], {"polygonObject": 0}),
        ],
        smooth("plainCubeShape", "tweakedShape"),
    ),
    (
        "smooth a mesh with no level",
        [("displaySmoothness", ["plainCube"], {"divisionsU": 3, "pointsWire": 16})],
        smooth("plainCubeShape"),
    ),
]


def lit(*names):
    """What lights are, with their transforms and what they light."""
    calls = [
        ("ls", [], {"lights": True}),
        ("ls", [], {"selection": True}),
        ("listConnections", ["defaultLightSet"], {"connections": True, "plugs": True}),
        ("listConnections", ["lightLinker1"], {"connections": True, "plugs": True}),
    ]
    for name in names:
        calls.append(("nodeType", [name], {}))
        calls.append(("listRelatives", [name], {"parent": True, "fullPath": True}))
        for attribute in ("intensity", "color", "emitDiffuse", "emitSpecular"):
            calls.append(("getAttr", ["%s.%s" % (name, attribute)], {}))
    return calls


CASES["names"] += [
    (
        "make a directional light",
        [("directionalLight", [], {})],
        lit("directionalLightShape1"),
    ),
    (
        "make directional lights by name",
        [
            ("directionalLight", [], {"name": "shot_key"}),
            ("directionalLight", [], {"name": "shot_key"}),
            ("directionalLight", [], {"intensity": 1.1}),
        ],
        lit("shot_keyShape", "shot_keyShape1", "directionalLightShape1"),
    ),
    (
        "make an ambient light",
        [
            ("ambientLight", [], {"name": "shot_amb"}),
            ("ambientLight", [], {"intensity": 1, "ambientShade": 0}),
        ],
        lit("shot_ambShape", "ambientLightShape1")
        + [
            ("getAttr", ["shot_ambShape.ambientShade"], {}),
            ("getAttr", ["ambientLightShape1.ambientShade"], {}),
        ],
    ),
    (
        "make a spot light",
        [
            ("spotLight", [], {"name": "gate__wind_ctrl"}),
            ("spotLight", [], {"name": "gate", "coneAngle": 30}),
        ],
        lit("gate__wind_ctrlShape", "gateShape")
        + [
            ("getAttr", ["gate__wind_ctrlShape.coneAngle"], {}),
            ("getAttr", ["gateShape.coneAngle"], {}),
        ],
    ),
    (
        "make a point light",
        [("pointLight", [], {"name": "bulb", "rgb": (1.0, 0.5, 0.25)})],
        lit("bulbShape"),
    ),
    (
        "ask a light for its values",
        [("directionalLight", [], {"name": "asked", "intensity": 2.5})],
        [
            ("directionalLight", ["asked"], {"query": True, "intensity": True}),
            ("directionalLight", ["askedShape"], {"query": True, "intensity": True}),
            ("directionalLight", ["askedShape"], {"query": True, "rgb": True}),
        ],
    ),
    (
        "change a light",
        [
            ("directionalLight", [], {"name": "changed"}),
            ("directionalLight", ["changedShape"], {"edit": True, "intensity": 3.0}),
            ("directionalLight", ["changed"], {"edit": True, "rgb": (0.0, 1.0, 0.0)}),
        ],
        lit("changedShape"),
    ),
    (
        "make a light under the selection",
        [("select", ["grpA"], {}), ("directionalLight", [], {"name": "under"})],
        lit("underShape"),
    ),
    (
        "make a sound",
        [
            (
                "sound",
                [],
                {"offset": 12, "file": "$PY_MAYA_SAMPLES/missing.wav", "name": "track"},
            )
        ],
        [
            ("ls", [], {"type": "audio"}),
            ("getAttr", ["track.filename"], {}),
            ("getAttr", ["track.offset"], {}),
            ("getAttr", ["track.order"], {}),
            ("sound", ["track"], {"query": True, "file": True}),
            ("sound", ["track"], {"query": True, "offset": True}),
            ("sound", ["track"], {"query": True, "length": True}),
            ("listConnections", ["track"], {"connections": True, "plugs": True}),
            ("ls", [], {"selection": True}),
        ],
    ),
    (
        "make sounds with no file",
        [("sound", [], {"name": "quiet"}), ("sound", [], {}), ("sound", [], {})],
        [
            ("ls", [], {"type": "audio"}),
            ("getAttr", ["quiet.filename"], {}),
            ("getAttr", ["quiet.offset"], {}),
        ],
    ),
    (
        "change a sound",
        [
            ("sound", [], {"name": "moved", "offset": 3}),
            (
                "sound",
                ["moved"],
                {"edit": True, "file": "$PY_MAYA_SAMPLES/other.wav", "offset": 20},
            ),
        ],
        [
            ("getAttr", ["moved.filename"], {}),
            ("getAttr", ["moved.offset"], {}),
            ("sound", ["moved"], {"query": True, "offset": True}),
        ],
    ),
    (
        "ask the session how it evaluates",
        [],
        [
            ("evaluationManager", [], {"query": True, "mode": True}),
            ("evaluationManager", [], {"query": True, "enabled": True}),
            ("cycleCheck", [], {"query": True, "evaluation": True}),
            ("reference", ["grpA"], {"isNodeReferenced": True}),
            ("reference", ["grpA"], {"query": True, "isNodeReferenced": True}),
            ("reference", ["nope"], {"isNodeReferenced": True}),
            ("referenceQuery", ["grpA"], {"isNodeReferenced": True}),
        ],
    ),
    (
        "change how the session evaluates",
        [
            ("evaluationManager", [], {"mode": "off"}),
            ("cycleCheck", [], {"evaluation": False}),
        ],
        [
            ("evaluationManager", [], {"query": True, "mode": True}),
            ("cycleCheck", [], {"query": True, "evaluation": True}),
        ],
    ),
    (
        "evaluate in parallel",
        [("evaluationManager", [], {"mode": "parallel"})],
        [("evaluationManager", [], {"query": True, "mode": True})],
    ),
    (
        "evaluate in a mode Maya lacks",
        [("evaluationManager", [], {"mode": "sometimes"})],
        [("evaluationManager", [], {"query": True, "mode": True})],
    ),
    (
        "walk up from a node",
        [("pickWalk", ["|grpA|cube"], {"direction": "up"})],
        [("ls", [], {"selection": True, "long": True})],
    ),
    (
        "walk around the selection",
        [
            ("select", ["|grpA|cube|cubeShape"], {}),
            ("pickWalk", [], {"direction": "up"}),
            ("pickWalk", [], {"direction": "up"}),
            ("pickWalk", [], {"direction": "up"}),
        ],
        [("ls", [], {"selection": True, "long": True})],
    ),
    (
        "walk down and across",
        [
            ("pickWalk", ["grpA"], {"direction": "down"}),
            ("pickWalk", [], {"direction": "right"}),
            ("pickWalk", [], {"direction": "left"}),
            ("pickWalk", [], {"direction": "left"}),
        ],
        [("ls", [], {"selection": True, "long": True})],
    ),
    (
        "select everything",
        [("select", [], {"all": True})],
        [("ls", [], {"selection": True, "long": True})],
    ),
]

CASES["points"] += [
    (
        "measure curves and centers",
        [],
        [
            ("objectCenter", ["plainCube"], {"gl": True}),
            ("objectCenter", ["plainCube"], {}),
            ("objectCenter", ["tweaked"], {"gl": True}),
            ("objectCenter", ["cubes"], {"gl": True}),
            ("objectCenter", ["wavy"], {"gl": True}),
            ("objectCenter", ["plainCube"], {"x": True}),
            ("listHistory", ["skinned"], {"historyAttr": True}),
            (
                "listHistory",
                ["skinned"],
                {"historyAttr": True, "pruneDagObjects": True},
            ),
            ("listHistory", ["skinned"], {"historyAttr": True, "levels": 1}),
            (
                "listHistory",
                ["skinned"],
                {
                    "future": False,
                    "pruneDagObjects": True,
                    "fastIteration": True,
                    "leaf": False,
                },
            ),
            ("listHistory", ["skinned"], {"fastIteration": True}),
        ],
    ),
]

SCALED_KEYS = keys("splineCurve", "linearCurve")
CASES["curves"] += [
    (
        "scale keys into a new range",
        [
            (
                "scaleKey",
                ["splineCurve"],
                {"time": (1, 24), "newStartTime": 10, "newEndTime": 56},
            )
        ],
        SCALED_KEYS,
    ),
    (
        "scale some keys into a new range",
        [
            (
                "scaleKey",
                ["splineCurve"],
                {"time": (5, 14), "newStartTime": 5, "newEndTime": 11},
            )
        ],
        SCALED_KEYS,
    ),
    (
        "scale the keys of nodes into a new range",
        [
            (
                "scaleKey",
                ["spline", "linear"],
                {"time": (1, 24), "newStartTime": 1, "newEndTime": 12.5},
            )
        ],
        SCALED_KEYS,
    ),
    (
        "scale keys in time about a pivot",
        [("scaleKey", ["splineCurve"], {"timeScale": 2.0, "timePivot": 5.0})],
        SCALED_KEYS,
    ),
    (
        "scale keys in value about a pivot",
        [("scaleKey", ["linearCurve"], {"valueScale": 0.5, "valuePivot": 4.0})],
        SCALED_KEYS,
    ),
    (
        "scale keys with every flag",
        [
            (
                "scaleKey",
                ["splineCurve"],
                {
                    "includeUpperBound": True,
                    "timeScale": 1.0,
                    "time": ("5:14",),
                    "valuePivot": 4.0,
                    "floatScale": 1.0,
                    "timePivot": 5.0,
                    "valueScale": -1.0,
                },
            )
        ],
        SCALED_KEYS,
    ),
    (
        "mirror keys in time",
        [("scaleKey", ["linearCurve"], {"timeScale": -1.0, "timePivot": 12.0})],
        SCALED_KEYS,
    ),
    (
        "scale the selected keys with none selected",
        [
            (
                "scaleKey",
                [],
                {"timeScale": -1.0, "timePivot": 3.0, "animation": "keys"},
            ),
            ("scaleKey", ["splineCurve"], {"timeScale": 2.0, "animation": "keys"}),
        ],
        SCALED_KEYS,
    ),
    (
        "delete keys by kind",
        [("delete", ["spline"], {"channels": True})],
        keys("linearCurve") + drives("spline.translateX"),
    ),
    (
        "delete static channels",
        [
            ("setKeyframe", ["flat.translateY"], {"time": 1, "value": 2.0}),
            ("setKeyframe", ["flat.translateY"], {"time": 9, "value": 2.0}),
            ("delete", ["flat"], {"staticChannels": True}),
        ],
        drives("flat.translateY", "flat.translateX"),
    ),
    (
        "delete static channels of everything",
        [
            ("setKeyframe", ["flat.translateY"], {"time": 1, "value": 2.0}),
            ("setKeyframe", ["flat.translateY"], {"time": 9, "value": 2.0}),
            ("delete", [], {"staticChannels": True}),
        ],
        drives("flat.translateY", "flat.translateX", "single.translateX"),
    ),
    (
        "delete the curves of a node by time",
        [("delete", ["spline"], {"timeAnimationCurves": True})],
        drives("spline.translateX", "linear.translateX"),
    ),
    (
        "delete what drives a plug",
        [("delete", ["spline.translateX"], {"inputConnectionsAndNodes": True})],
        drives("spline.translateX") + [("ls", [], {"type": "animCurve"})],
    ),
]

EDITS = [
    ("referenceQuery", ["eRN"], {"editStrings": True}),
    ("referenceQuery", ["eRN"], {"editStrings": True, "failedEdits": True}),
    ("referenceQuery", ["eRN"], {"editNodes": True}),
    ("listConnections", ["localLoc"], {"connections": True, "plugs": True}),
]
OFF = {"removeEdits": True, "failedEdits": True, "successfulEdits": True}
CASES["refedits"] = [
    ("ask for the edits of a reference", [], EDITS),
    (
        "remove the value edits of a plug",
        [
            (
                "referenceEdit",
                ["|localGrp|e:refCube.translateX"],
                dict(OFF, editCommand="setAttr"),
            )
        ],
        EDITS,
    ),
    (
        "remove the value edits of a plug by its short name",
        [("referenceEdit", ["e:refCube.translateX"], dict(OFF, editCommand="setAttr"))],
        EDITS,
    ),
    (
        "remove the value edits of a node",
        [("referenceEdit", ["e:refCube"], dict(OFF, editCommand="setAttr"))],
        EDITS,
    ),
    (
        "remove every edit of a node",
        [("referenceEdit", ["e:refCube"], dict(OFF))],
        EDITS,
    ),
    (
        "remove the value edits of a reference",
        [("referenceEdit", ["eRN"], dict(OFF, editCommand="setAttr"))],
        EDITS,
    ),
    (
        "remove every edit of a reference",
        [("referenceEdit", ["eRN"], dict(OFF))],
        EDITS,
    ),
    (
        "remove a connection edit",
        [
            (
                "referenceEdit",
                ["localLoc.rotate", "e:refCube.rotate"],
                dict(OFF, editCommand="connectAttr", onReferenceNode="eRN"),
            )
        ],
        EDITS,
    ),
    (
        "remove the connection edits of a plug",
        [
            (
                "referenceEdit",
                ["e:refCube.translate"],
                dict(OFF, editCommand="connectAttr", onReferenceNode="eRN"),
            )
        ],
        EDITS,
    ),
    (
        "remove a disconnection edit",
        [
            (
                "referenceEdit",
                ["e:polyCube1.output", "e:refCubeShape.inMesh"],
                dict(OFF, editCommand="disconnectAttr", onReferenceNode="eRN"),
            )
        ],
        EDITS,
    ),
    (
        "remove a parent edit",
        [
            (
                "referenceEdit",
                ["e:refCube", "localGrp"],
                dict(OFF, editCommand="parent", onReferenceNode="eRN"),
            )
        ],
        EDITS,
    ),
    (
        "remove the parent edits of a node",
        [
            (
                "referenceEdit",
                ["e:refCube"],
                dict(OFF, editCommand="parent", onReferenceNode="eRN"),
            )
        ],
        EDITS,
    ),
    (
        "remove the attribute edits of a node",
        [
            ("referenceEdit", ["e:refCube"], dict(OFF, editCommand="addAttr")),
            ("referenceEdit", ["e:refCube"], dict(OFF, editCommand="deleteAttr")),
        ],
        EDITS,
    ),
    (
        "remove the lock edits of a node",
        [("referenceEdit", ["e:refCubeShape"], dict(OFF, editCommand="lock"))],
        EDITS,
    ),
    (
        "remove only the failed edits",
        [("referenceEdit", ["eRN"], {"removeEdits": True, "failedEdits": True})],
        EDITS,
    ),
    (
        "remove only the successful edits",
        [
            (
                "referenceEdit",
                ["eRN"],
                {"removeEdits": True, "failedEdits": False, "successfulEdits": True},
            )
        ],
        EDITS,
    ),
    (
        "remove edits with no flag of which",
        [("referenceEdit", ["eRN"], {"removeEdits": True})],
        EDITS,
    ),
    (
        "remove the edits of a missing node",
        [("referenceEdit", ["e:nope"], dict(OFF, editCommand="setAttr"))],
        EDITS,
    ),
    (
        "remove the edits of a local node",
        [("referenceEdit", ["localLoc"], dict(OFF, editCommand="setAttr"))],
        EDITS,
    ),
    (
        "remove edits on another reference node",
        [
            (
                "referenceEdit",
                ["e:refCube.translateX"],
                dict(OFF, editCommand="setAttr", onReferenceNode="nopeRN"),
            )
        ],
        EDITS,
    ),
]


HISTORY_FLAGS = []
for word in ("skinned", "latticed", "tweaked", "history"):
    HISTORY_FLAGS += [
        ("listHistory", [word], {}),
        ("listHistory", [word], {"historyAttr": True}),
        ("listHistory", [word], {"historyAttr": True, "levels": 1}),
        ("listHistory", [word], {"historyAttr": True, "pruneDagObjects": True}),
        ("listHistory", [word], {"pruneDagObjects": True}),
        ("listHistory", [word], {"fastIteration": True}),
        (
            "listHistory",
            [word],
            {
                "future": False,
                "pruneDagObjects": True,
                "fastIteration": True,
                "leaf": False,
            },
        ),
        (
            "listHistory",
            [word],
            {"future": False, "pruneDagObjects": True, "leaf": False},
        ),
    ]
CASES["points"] += [("list history with the other flags", [], HISTORY_FLAGS)]
CASES["names"] += [
    (
        "delete the constraints of a node",
        [("delete", ["grpA"], {"constraints": True})],
        [
            ("ls", [], {"type": "constraint"}),
            ("listConnections", ["grpA"], {"connections": True, "plugs": True}),
            ("getAttr", ["grpA.translate"], {}),
            ("getAttr", ["grpA.rotate"], {}),
            ("ls", ["grpA"], {}),
        ],
    ),
    (
        "delete the constraints of a node that has none",
        [("delete", ["grpB"], {"constraints": True})],
        [("ls", [], {"type": "constraint"}), ("ls", ["grpB"], {})],
    ),
    (
        "walk down from a leaf and across the world",
        [
            ("pickWalk", ["|grpA|cube|cubeShape"], {"direction": "down"}),
            ("pickWalk", ["grpB"], {"direction": "right"}),
            ("pickWalk", [], {"direction": "right"}),
            ("pickWalk", ["grpA"], {"direction": "left"}),
            ("pickWalk", ["grpA", "grpB"], {"direction": "down"}),
            ("pickWalk", [], {}),
        ],
        [("ls", [], {"selection": True, "long": True})],
    ),
]
CASES["curves"] += [
    (
        "delete the static channels of a node with one key",
        [("delete", ["single"], {"staticChannels": True})],
        drives("single.translateX"),
    ),
    (
        "delete the channels of two nodes",
        [("delete", ["spline", "linear"], {"channels": True})],
        drives("spline.translateX", "linear.translateX")
        + [("ls", [], {"type": "animCurve"})],
    ),
    (
        "delete every channel",
        [("select", ["flat"], {}), ("delete", [], {"channels": True})],
        drives("flat.translateX", "linear.translateX"),
    ),
]


def keyed_camera():
    """A camera keyed on its transform and its shape, and a driven key."""
    driven = {"currentDriver": "driver.translateZ"}
    return [
        ("camera", [], {"name": "cam"}),
        ("setKeyframe", ["cam1.translateX"], {"time": 1, "value": 1.0}),
        ("setKeyframe", ["cam1.translateX"], {"time": 5, "value": 2.0}),
        ("setKeyframe", ["camShape1.focalLength"], {"time": 1, "value": 30.0}),
        ("setKeyframe", ["camShape1.focalLength"], {"time": 5, "value": 40.0}),
        (
            "setDrivenKeyframe",
            ["cam1.translateY"],
            dict(driven, driverValue=0.0, value=0.0),
        ),
        (
            "setDrivenKeyframe",
            ["cam1.translateY"],
            dict(driven, driverValue=1.0, value=3.0),
        ),
    ]


def node_keys(node, *plugs):
    """What the key commands answer for a node by its name."""
    calls = [
        ("keyframe", [node], {"query": True, "name": True}),
        ("keyframe", [node], {"query": True, "keyframeCount": True}),
        ("keyTangent", [node], {"query": True, "inTangentType": True}),
        ("ls", [], {"type": "animCurve"}),
    ]
    for plug in plugs:
        calls.append(("keyframe", [plug], {"query": True, "keyframeCount": True}))
        calls.append(("listConnections", [plug], {"source": True, "plugs": True}))
    return calls


CAMERA_KEYS = node_keys("cam1", "cam1.translateX", "camShape1.focalLength") + [
    (
        "keyframe",
        ["cam1"],
        {"query": True, "keyframeCount": True, "attribute": "focalLength"},
    ),
    (
        "keyframe",
        ["cam1"],
        {"query": True, "name": True, "attribute": ["focalLength", "translateX"]},
    ),
    ("keyframe", ["cam1"], {"query": True, "name": True, "attribute": "nothing"}),
    (
        "keyframe",
        ["cam1"],
        {"query": True, "keyframeCount": True, "attribute": "visibility"},
    ),
    ("keyframe", ["camShape1"], {"query": True, "name": True}),
    ("findKeyframe", ["cam1"], {"which": "last"}),
    ("findKeyframe", ["cam1"], {"curve": True}),
]


def left(*nodes):
    """Whether nodes are there still and what drives the plugs they drove."""
    calls = [("objExists", [node], {}) for node in nodes]
    for plug in ("spline.translateY", "linear.translateY", "spline.translateX"):
        calls.append(("listConnections", [plug], {"source": True, "plugs": True}))
    calls.append(("ls", [], {"type": "unitConversion"}))
    calls.append(("ls", [], {"type": "animCurve"}))
    return calls


INPUTS_GONE = ("delete", ["spline.translateY"], {"inputConnectionsAndNodes": True})
NOT_KEYABLE = set_attr("spline.translateX", keyable=False)
CASES["curves"] += [
    ("keys of a camera by its transform", keyed_camera(), CAMERA_KEYS),
    (
        "cut the keys of a camera",
        keyed_camera() + [("cutKey", ["cam1"], {"clear": True})],
        CAMERA_KEYS,
    ),
    (
        "delete the channels of a camera",
        keyed_camera() + [("delete", ["cam1"], {"channels": True})],
        CAMERA_KEYS,
    ),
    (
        "delete the channels of a camera but those of time",
        keyed_camera()
        + [("delete", ["cam1"], {"channels": True, "timeAnimationCurves": False})],
        CAMERA_KEYS,
    ),
    (
        "delete the channels of a camera but the driven keys",
        keyed_camera()
        + [("delete", ["cam1"], {"channels": True, "unitlessAnimationCurves": False})],
        CAMERA_KEYS,
    ),
    (
        "change the keys of a camera by its transform",
        keyed_camera()
        + [
            ("keyTangent", ["cam1"], {"inTangentType": "linear"}),
            ("scaleKey", ["cam1"], {"valueScale": 2.0}),
            ("keyframe", ["cam1"], {"relative": True, "valueChange": 1.0}),
        ],
        CAMERA_KEYS
        + keys("cam1_translateX", "camShape1_focalLength", "cam1_translateY"),
    ),
    (
        "key a camera by attribute",
        [
            ("camera", [], {"name": "cam"}),
            ("setKeyframe", ["cam1"], {"attribute": "focalLength", "time": 3}),
            (
                "setKeyframe",
                ["cam1"],
                {"attribute": ["focalLength", "translateX"], "time": 4},
            ),
            ("setKeyframe", ["cam1"], {"attribute": "visibility", "time": 3}),
            ("setKeyframe", ["cam1"], {"attribute": "nothing", "time": 3}),
            (
                "setKeyframe",
                ["cam1"],
                {"attribute": ["nothing", "translateY"], "time": 3},
            ),
        ],
        CAMERA_KEYS,
    ),
    (
        "drive a camera and its shape by attribute",
        [
            ("camera", [], {"name": "cam"}),
            (
                "setDrivenKeyframe",
                ["cam1"],
                {"attribute": "visibility", "currentDriver": "driver.translateZ"},
            ),
        ],
        node_keys("cam1", "cam1.visibility", "camShape1.visibility"),
    ),
    (
        "keys of a plug that is not keyable",
        [NOT_KEYABLE],
        node_keys("spline", "spline.translateX"),
    ),
    (
        "keys of a plug in the channel box",
        [NOT_KEYABLE, set_attr("spline.translateX", channelBox=True)],
        node_keys("spline", "spline.translateX"),
    ),
    (
        "cut the keys of a plug that is not keyable",
        [NOT_KEYABLE, ("cutKey", ["spline"], {"clear": True})],
        node_keys("spline", "spline.translateX"),
    ),
    (
        "delete the channels of a plug that is not keyable",
        [NOT_KEYABLE, ("delete", ["spline"], {"channels": True})],
        node_keys("spline", "spline.translateX"),
    ),
    (
        "delete what drives a plug, a transform",
        [
            create("transform", name="ctrl"),
            connect("ctrl.translateX", "spline.translateY"),
            connect("ctrl.translateY", "linear.translateY"),
            INPUTS_GONE,
        ],
        left("ctrl"),
    ),
    (
        "delete what drives a plug, a transform of its own",
        [
            create("transform", name="ctrl"),
            connect("ctrl.translateX", "spline.translateY"),
            INPUTS_GONE,
        ],
        left("ctrl"),
    ),
    (
        "delete what drives a plug, a shared node",
        [
            create("multiplyDivide", name="shared"),
            connect("shared.outputX", "spline.translateY"),
            connect("shared.outputY", "linear.translateY"),
            INPUTS_GONE,
        ],
        left("shared"),
    ),
    (
        "delete what drives a plug, a node of its own",
        [
            create("multiplyDivide", name="lone"),
            connect("lone.outputX", "spline.translateY"),
            INPUTS_GONE,
        ],
        left("lone"),
    ),
    (
        "delete what drives a plug through a conversion",
        [
            create("transform", name="src"),
            connect("src.rotateX", "spline.translateY"),
            INPUTS_GONE,
        ],
        left("src"),
    ),
    (
        "delete what drives a plug, a shared curve",
        [
            connect("splineCurve.output", "linear.translateY"),
            ("delete", ["spline.translateX"], {"inputConnectionsAndNodes": True}),
        ],
        left("splineCurve"),
    ),
    (
        "delete what drives a plug, a driven key",
        [
            (
                "setDrivenKeyframe",
                ["spline.translateY"],
                {
                    "currentDriver": "driver.translateZ",
                    "driverValue": 0.0,
                    "value": 0.0,
                },
            ),
            INPUTS_GONE,
        ],
        left("driver"),
    ),
    (
        "delete what drives a plug, a node with inputs",
        [
            create("multiplyDivide", name="first"),
            create("plusMinusAverage", name="second"),
            connect("second.output1D", "first.input1X"),
            connect("first.outputX", "spline.translateY"),
            INPUTS_GONE,
        ],
        left("first", "second"),
    ),
    (
        "delete what drives a plug, a keyed node",
        [
            create("multiplyDivide", name="first"),
            ("setKeyframe", ["first.input1X"], {"time": 1, "value": 1.0}),
            connect("first.outputX", "spline.translateY"),
            INPUTS_GONE,
        ],
        left("first"),
    ),
    (
        "delete what drives a node",
        [("delete", ["spline"], {"inputConnectionsAndNodes": True})],
        left("spline"),
    ),
    (
        "delete what drives a free plug",
        [("delete", ["spline.translateZ"], {"inputConnectionsAndNodes": True})],
        left("spline"),
    ),
    (
        "scale keys into a range of one time",
        [
            (
                "scaleKey",
                ["spline"],
                {"time": (5, 5), "newStartTime": 2, "newEndTime": 8},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "scale keys from a time on",
        [
            (
                "scaleKey",
                ["spline"],
                {"time": ("5:",), "newStartTime": 30, "newEndTime": 40},
            )
        ],
        keys("splineCurve"),
    ),
    (
        "scale the value of the last key",
        [("scaleKey", ["linear"], {"time": (24, 24), "valueScale": 2.0})],
        keys("linearCurve"),
    ),
    (
        "new keys take the tangents of the session",
        [
            (
                "keyTangent",
                [],
                {"global": True, "inTangentType": "linear", "outTangentType": "linear"},
            ),
            (
                "keyTangent",
                [],
                {
                    "query": True,
                    "global": True,
                    "inTangentType": True,
                    "outTangentType": True,
                },
            ),
            (
                "setDrivenKeyframe",
                ["flat.translateY"],
                {
                    "currentDriver": "driver.translateZ",
                    "driverValue": 0.0,
                    "value": 0.0,
                },
            ),
            (
                "setDrivenKeyframe",
                ["flat.translateY"],
                {
                    "currentDriver": "driver.translateZ",
                    "driverValue": 1.0,
                    "value": 3.0,
                },
            ),
            connect("spline.translateX", "flat.translateZ"),
            ("bakeResults", ["flat.translateZ"], {"time": (1, 3)}),
            (
                "keyTangent",
                [],
                {"global": True, "inTangentType": "auto", "outTangentType": "auto"},
            ),
        ],
        keys("flat.translateY", "flat.translateZ"),
    ),
    (
        "find keys by attribute",
        [],
        [
            (
                "findKeyframe",
                ["spline"],
                {"attribute": ["translateX", "translateY"], "which": "last"},
            ),
            ("findKeyframe", ["spline"], {"attribute": "tx", "which": "first"}),
            ("findKeyframe", ["spline"], {"attribute": "translateX", "curve": True}),
        ],
    ),
]
CASES["names"] += [
    (
        "walk from an instance",
        [
            create("transform", name="g1"),
            create("transform", name="g2"),
            create("transform", name="before", parent="g2"),
            create("transform", name="box", parent="g1"),
            create("transform", name="after", parent="g1"),
            ("parent", ["|g1|box", "g2"], {"addObject": True}),
            ("pickWalk", ["|g2|box"], {"direction": "up"}),
            ("pickWalk", ["|g2|box"], {"direction": "left"}),
            ("pickWalk", ["|g1|box"], {"direction": "right"}),
            ("pickWalk", ["|g2|box"], {"direction": "down"}),
        ],
        [("ls", [], {"selection": True, "long": True})],
    ),
]


def states(*plugs):
    """The states and the value of plugs."""
    calls = []
    for plug in plugs:
        for flag in ("lock", "keyable", "channelBox", "settable"):
            calls.append(("getAttr", [plug], {flag: True}))
        calls.append(("getAttr", [plug], {}))
    return calls


MIRROR = add("direct", longName="mirror", proxy="shown.ranged")
MIRRORED = states("direct.mirror", "shown.ranged")
CASES["queries"] += [
    (
        "add a proxy to two nodes, one that has the name",
        [
            create("transform", name="one"),
            create("transform", name="two"),
            add("two", longName="size"),
            ("addAttr", ["one", "two"], {"longName": "size", "proxy": "shown.ranged"}),
        ],
        [
            ("listConnections", ["one.size"], {"source": True, "plugs": True}),
            ("listConnections", ["two.size"], {"source": True, "plugs": True}),
            ("addAttr", ["one.size"], {"query": True, "usedAsProxy": True}),
            ("addAttr", ["two.size"], {"query": True, "usedAsProxy": True}),
        ],
    ),
    (
        "lock a proxy attribute",
        [
            MIRROR,
            set_attr("direct.mirror", lock=True),
            set_attr("direct.mirror", 1.5),
            set_attr("shown.ranged", 1.25),
        ],
        MIRRORED,
    ),
    (
        "lock the plug of a proxy",
        [MIRROR, set_attr("shown.ranged", lock=True), set_attr("direct.mirror", 1.5)],
        MIRRORED,
    ),
    (
        "unlock a proxy whose plug is locked",
        [
            MIRROR,
            set_attr("shown.ranged", lock=True),
            set_attr("direct.mirror", lock=False),
            set_attr("direct.mirror", 1.5),
        ],
        MIRRORED,
    ),
    (
        "lock a proxy with a value",
        [MIRROR, set_attr("direct.mirror", 1.5, lock=True)],
        MIRRORED,
    ),
    (
        "make a proxy not keyable",
        [MIRROR, set_attr("direct.mirror", keyable=False)],
        MIRRORED,
    ),
    (
        "make the plug of a proxy not keyable",
        [MIRROR, set_attr("shown.ranged", keyable=False)],
        MIRRORED,
    ),
    (
        "show a proxy in the channel box",
        [MIRROR, set_attr("direct.mirror", channelBox=True)],
        MIRRORED,
    ),
]


def lone_driven(*inputs):
    """Driven keys of one plug at the driver values given."""
    edits = []
    for number in inputs:
        edits.append(
            (
                "setDrivenKeyframe",
                ["spline.translateY"],
                {
                    "currentDriver": "driver.translateZ",
                    "driverValue": number,
                    "value": 1.0 + number,
                },
            )
        )
    return edits


CASES["curves"] += [
    (
        "ask for a lone driven key past 0",
        lone_driven(3.0),
        node_keys("spline", "spline.translateY"),
    ),
    (
        "ask for a lone driven key at 0",
        lone_driven(0.0),
        node_keys("spline", "spline.translateY"),
    ),
    (
        "ask for a lone driven key before 0",
        lone_driven(-2.0),
        node_keys("spline", "spline.translateY"),
    ),
    (
        "ask for two driven keys past 0",
        lone_driven(3.0, 5.0),
        node_keys("spline", "spline.translateY"),
    ),
]
SELECTED = [("ls", [], {"selection": True, "long": True})]
CASES["points"] += [
    (
        "duplicate one of the nodes selected",
        [("select", ["cubes", "plainCube"], {}), ("duplicate", ["cubes"], {})],
        SELECTED,
    ),
    (
        "duplicate a node that is not selected",
        [("select", ["plainCube"], {}), ("duplicate", ["cubes"], {})],
        SELECTED,
    ),
    (
        "duplicate two nodes, one selected",
        [
            ("select", ["plainCube", "cubes"], {}),
            ("duplicate", ["cubes", "|cubes|inA"], {}),
        ],
        SELECTED,
    ),
    (
        "duplicate the nodes selected",
        [("select", ["cubes", "|cubes|inA"], {}), ("duplicate", [], {})],
        SELECTED,
    ),
    (
        "instance one of the nodes selected",
        [("select", ["cubes", "plainCube"], {}), ("instance", ["cubes"], {})],
        SELECTED,
    ),
]
CASES["names"] += [
    (
        "make lights in namespaces the scene lacks",
        [
            ("directionalLight", [], {"name": "fresh:sun"}),
            ("pointLight", [], {"name": "fresh:deep:lamp"}),
        ],
        [
            ("ls", [], {"type": "light", "long": True}),
            ("namespaceInfo", [], {"listOnlyNamespaces": True, "recurse": True}),
            ("ls", [], {"selection": True, "long": True}),
        ],
    ),
]
CASES["queries"] += [
    (
        "ask for names Maya cannot read",
        [],
        [
            ("getAttr", ["direct.bad name!"], {}),
            ("getAttr", ["direct.bad-name"], {}),
            ("getAttr", ["direct.nothing"], {}),
            ("listConnections", ["direct.bad name"], {}),
            ("listSets", [], {"object": "nothing"}),
            ("listSets", [], {"object": "persp"}),
        ],
    ),
]
CASES["underworld"] = [
    (
        "sets of a curve on a surface",
        [],
        [
            ("listSets", [], {"object": "b|planeShape->|curve1|curve1Shape"}),
            ("listSets", [], {"object": "b|planeShape->|curve1"}),
            ("listSets", [], {"object": "b|planeShape"}),
        ],
    ),
    (
        "sets of a curve on a surface taken out of its set",
        [("sets", ["b|planeShape"], {"remove": "initialShadingGroup"})],
        [
            ("listSets", [], {"object": "b|planeShape->|curve1|curve1Shape"}),
            ("listSets", [], {"object": "b|planeShape"}),
        ],
    ),
]


def through_compound(*edits):
    """Edits on a plug a connection drives through its parent."""
    return [
        create("transform", name="ctrl"),
        connect("ctrl.scale", "spline.scale"),
    ] + list(edits)


CASES["curves"] += [
    (
        "bake a plug driven through its compound",
        through_compound(("bakeResults", ["spline.scaleX"], {"time": (1, 3)})),
        drives("spline.scaleX") + [("ls", [], {"type": "animCurve"})],
    ),
    (
        "key a plug driven through its compound",
        through_compound(("setKeyframe", ["spline.scaleX"], {"time": 1, "value": 2.0})),
        drives("spline.scaleX") + [("ls", [], {"type": "animCurve"})],
    ),
    (
        "delete the channels of a curve",
        [("delete", ["splineCurve"], {"channels": True})],
        drives("spline.translateX") + [("ls", [], {"type": "animCurve"})],
    ),
]
CASES["points"] += [
    (
        "instance a shape that is selected",
        [("select", ["plainCubeShape"], {}), ("instance", [], {})],
        SELECTED,
    ),
    (
        "duplicate a shape that is selected",
        [("select", ["plainCubeShape"], {}), ("duplicate", [], {})],
        SELECTED,
    ),
    (
        "smooth a mesh and see what is selected",
        [("select", ["cubes"], {}), ("deltaMush", ["plainCubeShape"], {})],
        SELECTED,
    ),
]
CASES["names"] += [
    (
        "ask for the sets of names Maya cannot tell",
        [],
        [
            ("listSets", [], {"object": "cube"}),
            ("listSets", [], {"object": "bad name!"}),
            ("listSets", [], {"object": "grpA|cube"}),
        ],
    ),
]
CASES["underworld"] += [
    (
        "walk from a curve on a surface",
        [("pickWalk", ["b|planeShape->|curve1"], {"direction": "up"})],
        [("ls", [], {"selection": True, "long": True})],
    ),
]


def other_kind(*edits):
    """Three driven keys next to the keys over time of a node, then edits."""
    return lone_driven(-2.0, 3.0, 5.0) + list(edits)


OTHER_KIND = keys("splineCurve", "spline_translateY") + [
    (
        "keyframe",
        ["spline_translateY"],
        {"query": True, "time": (2, 8), "keyframeCount": True},
    ),
    (
        "keyframe",
        ["spline_translateY"],
        {"query": True, "float": (2, 8), "keyframeCount": True},
    ),
    (
        "keyframe",
        ["splineCurve"],
        {"query": True, "float": (2, 8), "keyframeCount": True},
    ),
    (
        "keyframe",
        ["splineCurve"],
        {"query": True, "time": (2, 8), "keyframeCount": True},
    ),
    ("keyframe", ["spline"], {"query": True, "time": (2, 8), "keyframeCount": True}),
    ("keyframe", ["spline"], {"query": True, "float": (2, 8), "keyframeCount": True}),
    (
        "keyframe",
        ["spline"],
        {"query": True, "float": (2, 8), "time": (2, 8), "keyframeCount": True},
    ),
    (
        "keyTangent",
        ["spline_translateY"],
        {"query": True, "time": (2, 8), "outTangentType": True},
    ),
]
CASES["curves"] += [
    ("pick keys by a range of the other kind", other_kind(), OTHER_KIND),
    (
        "change keys by a range of the other kind",
        other_kind(
            (
                "keyTangent",
                ["spline_translateY"],
                {"outTangentType": "flat", "time": (2, 8)},
            ),
            (
                "keyTangent",
                ["splineCurve"],
                {"outTangentType": "flat", "float": (2, 8)},
            ),
            ("keyTangent", ["spline"], {"outTangentType": "linear", "time": (2, 8)}),
            ("cutKey", ["spline_translateY"], {"time": (2, 8), "clear": True}),
            ("cutKey", ["splineCurve"], {"float": (2, 8), "clear": True}),
            (
                "keyframe",
                ["spline_translateY"],
                {"time": (2, 8), "relative": True, "valueChange": 1.0},
            ),
            ("scaleKey", ["spline_translateY"], {"time": (2, 8), "valueScale": 2.0}),
        ),
        OTHER_KIND,
    ),
]
CASES["names"] += [
    (
        "walk with nothing selected",
        [
            ("select", [], {"clear": True}),
            ("pickWalk", [], {"direction": "left"}),
        ],
        SELECTED,
    ),
    (
        "walk down with nothing selected",
        [
            ("select", [], {"clear": True}),
            ("pickWalk", [], {"direction": "down"}),
            ("pickWalk", [], {"direction": "down"}),
        ],
        SELECTED,
    ),
]


KEPT_SPACES = [
    ("namespaceInfo", [], {"listOnlyNamespaces": True, "recurse": True}),
    ("namespace", [], {"exists": "ns"}),
    ("ls", [], {"type": "transform"}),
]


def wired_to(*nodes):
    """The connections of nodes as Maya lists them, and by side."""
    calls = []
    for node in nodes:
        calls.append(("listConnections", [node], {"connections": True, "plugs": True}))
        calls.append(
            (
                "listConnections",
                [node],
                {"connections": True, "plugs": True, "destination": False},
            )
        )
        calls.append(
            (
                "listConnections",
                [node],
                {"connections": True, "plugs": True, "source": False},
            )
        )
    return calls


CASES["names"] += [
    (
        "a namespace stays once its node is renamed out of it",
        [("rename", ["ns:target", "freed"], {})],
        KEPT_SPACES,
    ),
    (
        "a namespace stays once its node is deleted",
        [("delete", ["ns:target"], {})],
        KEPT_SPACES,
    ),
    (
        "nested namespaces stay once their node is deleted",
        [
            ("namespace", [], {"addNamespace": "deep", "parent": "ns"}),
            create("transform", name="ns:deep:kid"),
            ("delete", ["ns:deep:kid"], {}),
            ("rename", ["ns:target", "freed"], {}),
        ],
        KEPT_SPACES + [("namespace", [], {"exists": "ns:deep"})],
    ),
    (
        "connections listed with those of their attribute",
        [
            connect("grpB.translateX", "ns:target.scaleX"),
            connect("grpB.visibility", "ns:target.visibility"),
            connect("grpB.translateY", "ns:target.scaleY"),
            connect("ns:target.scaleZ", "grpB.scaleZ"),
            connect("grpB.rotateX", "ns:target.rotateX"),
        ],
        wired_to("ns:target", "ns:target.scale"),
    ),
    (
        "connections of the elements of a multi listed by index",
        [
            create("plusMinusAverage", name="sum"),
            connect("grpB.translateX", "sum.input1D[3]"),
            connect("grpB.translateY", "sum.input1D[0]"),
            connect("grpB.scaleX", "sum.input3D[2].input3Dx"),
            connect("grpB.translateZ", "sum.input1D[5]"),
            connect("grpB.scaleY", "sum.input1D[1]"),
        ],
        wired_to("sum"),
    ),
    (
        "connect a child of a connected compound",
        [
            set_attr("grpB.scale", 2, 3, 4),
            connect("grpB.scale", "ns:target.scale"),
            connect("grpB.translateX", "ns:target.scaleY"),
        ],
        wired_to("ns:target.scale") + [("getAttr", ["ns:target.scale"], {})],
    ),
]
ALIASED = [
    ("listAttr", ["shown"], {"userDefined": True}),
    ("listAttr", ["shown"], {"userDefined": True, "shortNames": True}),
    ("listAttr", ["shown"], {"keyable": True}),
    ("listAttr", ["shown"], {}),
    ("listAttr", ["shown"], {"string": "ranged*"}),
    ("listAttr", ["shown"], {"string": "nick*"}),
    ("listAttr", ["shown"], {"string": "translate*"}),
    ("listAttr", ["shown.ranged"], {}),
    ("listAttr", ["shown.nick"], {}),
    ("listAttr", ["shown"], {"userDefined": True, "visible": True}),
    ("listAttr", ["shown"], {"scalar": True, "userDefined": True}),
    ("aliasAttr", ["shown"], {"query": True}),
]
CASES["queries"] += [
    (
        "list attributes that have aliases",
        [
            ("aliasAttr", ["nick", "shown.ranged"], {}),
            ("aliasAttr", ["zed", "shown.translateZ"], {}),
            ("aliasAttr", ["red", "shown.tintR"], {}),
        ],
        ALIASED,
    ),
]
CASES["layers"] += [
    (
        "sets of the nodes of animation layers",
        [],
        [
            ("listSets", [], {"object": "box_translateX_layerA"}),
            ("listSets", [], {"object": "box_translateZ_layerB"}),
            ("listSets", [], {"object": "box_translateX"}),
            ("listSets", [], {"object": "box"}),
            ("listSets", [], {"object": "boxShape"}),
            ("listSets", [], {"allSets": True}),
        ],
    ),
]


WHOLE_KEYS = [
    ("keyframe", ["driver"], {"query": True, "name": True}),
    ("keyframe", ["driver"], {"query": True, "keyframeCount": True}),
    (
        "listConnections",
        ["driver"],
        {"connections": True, "plugs": True, "destination": False},
    ),
]
CASES["curves"] += [
    (
        "key a whole node",
        [("setKeyframe", ["driver"], {"time": 4})],
        WHOLE_KEYS + [("getAttr", ["driver.translateX"], {"time": 4.0})],
    ),
    (
        "key a whole node with a value",
        [("setKeyframe", ["driver"], {"time": 6, "value": 2.5})],
        WHOLE_KEYS
        + [
            ("getAttr", ["driver.translateX"], {"time": 6.0}),
            ("getAttr", ["driver.visibility"], {"time": 6.0}),
            ("getAttr", ["driver.scaleY"], {"time": 6.0}),
        ],
    ),
    (
        "key a whole node with locked and hidden plugs",
        [
            ("setAttr", ["driver.translateY"], {"lock": True}),
            ("setAttr", ["driver.rotateY"], {"keyable": False}),
            ("setAttr", ["driver.scaleZ"], {"keyable": False, "channelBox": True}),
            ("setKeyframe", ["driver"], {"time": 3}),
        ],
        WHOLE_KEYS,
    ),
    (
        "key a whole node that has keys",
        [("setKeyframe", ["spline"], {"time": 5})],
        [
            ("keyframe", ["spline"], {"query": True, "name": True}),
            ("keyframe", ["spline"], {"query": True, "keyframeCount": True}),
            (
                "keyframe",
                ["splineCurve"],
                {"query": True, "timeChange": True, "valueChange": True},
            ),
        ],
    ),
    (
        "key a whole node at several times",
        [("setKeyframe", ["driver"], {"time": [7, 9]})],
        WHOLE_KEYS
        + [("keyframe", ["driver.translateY"], {"query": True, "timeChange": True})],
    ),
    (
        "key a whole node that has a driven key",
        [("setKeyframe", ["driven"], {"time": 2})],
        [
            ("keyframe", ["driven"], {"query": True, "name": True}),
            ("keyframe", ["driven"], {"query": True, "keyframeCount": True}),
            (
                "listConnections",
                ["driven"],
                {"connections": True, "plugs": True, "destination": False},
            ),
        ],
    ),
    (
        "key a whole camera",
        [("setKeyframe", ["persp"], {"time": 2})],
        [
            ("keyframe", ["persp"], {"query": True, "name": True}),
            ("keyframe", ["persp"], {"query": True, "keyframeCount": True}),
            ("keyframe", ["perspShape"], {"query": True, "name": True}),
        ],
    ),
    (
        "set a driven key on a whole node",
        [("setDrivenKeyframe", ["flat"], {"currentDriver": "driver.translateY"})],
        [
            ("keyframe", ["flat"], {"query": True, "name": True}),
            ("ls", [], {"type": "animCurve"}),
            (
                "listConnections",
                ["flat"],
                {"connections": True, "plugs": True, "destination": False},
            ),
        ],
    ),
    (
        "bake a whole node",
        [
            ("connectAttr", ["spline.translateX", "driver.translateZ"], {}),
            ("connectAttr", ["spline.rotateY", "driver.rotateY"], {}),
            ("bakeResults", ["driver"], {"time": (1, 3)}),
        ],
        WHOLE_KEYS
        + [
            (
                "keyframe",
                ["driver.translateZ"],
                {"query": True, "timeChange": True, "valueChange": True},
            )
        ],
    ),
    (
        "key a whole node with a connected plug",
        [
            ("connectAttr", ["spline.translateX", "driver.translateZ"], {}),
            ("setKeyframe", ["driver"], {"time": 2}),
        ],
        WHOLE_KEYS + [("ls", [], {"type": "pairBlend"})],
    ),
]


FREE_DRIVEN = ("setDrivenKeyframe", ["driver"], {"currentDriver": "spline.translateY"})
CASES["curves"] += [
    (
        "set a driven key on a whole node with no key",
        [FREE_DRIVEN],
        WHOLE_KEYS + [("ls", [], {"type": "animCurve"})],
    ),
    (
        "set a driven key on a whole node with a locked plug",
        [("setAttr", ["driver.scaleX"], {"lock": True}), FREE_DRIVEN],
        WHOLE_KEYS,
    ),
]


TYPED_MATRIX = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 4, 5, 6, 1]


def typed(name, plug, values, kind, *more):
    """A value set with `-type`, then read."""
    edits = list(more) + [("setAttr", [plug] + list(values), {"type": kind})]
    return (name, edits, [("getAttr", [plug], {})])


CASES["units"] += [
    typed("empty double array", "added.doubles", [[]], "doubleArray"),
    typed("double array of one number", "added.doubles", [3.5], "doubleArray"),
    typed("double array and more", "added.doubles", [[3.5], [4.5]], "doubleArray"),
    typed("double array of a bool", "added.doubles", [[True, 2]], "doubleArray"),
    typed("double array of text", "added.doubles", [["a"]], "doubleArray"),
    typed("double array of lists", "added.doubles", [[[1, 2]]], "doubleArray"),
    typed("double array as ints", "added.doubles", [[1, 2]], "Int32Array"),
    (
        "double array with no type",
        [("setAttr", ["added.doubles", [1.5]], {})],
        [("getAttr", ["added.doubles"], {})],
    ),
    typed(
        "int array of fractions", "added.ints", [[-7.5, 7.5, 0.5, 2.5]], "Int32Array"
    ),
    typed("int array past the range", "added.ints", [[2147483648]], "Int32Array"),
    typed("empty int array", "added.ints", [[]], "Int32Array"),
    typed(
        "float array",
        "added.floats",
        [[0.1, 2.5]],
        "floatArray",
        ("addAttr", ["added"], {"longName": "floats", "dataType": "floatArray"}),
    ),
    typed("matrix of fifteen", "added.dataMatrix", [TYPED_MATRIX[:15]], "matrix"),
    typed("matrix of fifteen loose", "added.dataMatrix", TYPED_MATRIX[:15], "matrix"),
    typed(
        "matrix of seventeen loose", "added.dataMatrix", TYPED_MATRIX + [9], "matrix"
    ),
    typed(
        "matrix in rows",
        "added.dataMatrix",
        [
            [
                TYPED_MATRIX[0:4],
                TYPED_MATRIX[4:8],
                TYPED_MATRIX[8:12],
                TYPED_MATRIX[12:16],
            ]
        ],
        "matrix",
    ),
    typed("matrix as doubles", "added.dataMatrix", [TYPED_MATRIX], "doubleArray"),
    (
        "matrix data with no type",
        [("setAttr", ["added.dataMatrix", TYPED_MATRIX], {})],
        [("getAttr", ["added.dataMatrix"], {})],
    ),
    (
        "matrix attribute with no type",
        [("setAttr", ["added.attrMatrix", TYPED_MATRIX], {})],
        [("getAttr", ["added.attrMatrix"], {})],
    ),
    typed(
        "float matrix",
        "added.single",
        [[0.1] * 16],
        "matrix",
        ("addAttr", ["added"], {"longName": "single", "attributeType": "fltMatrix"}),
    ),
    (
        "matrix of a multi",
        [
            (
                "addAttr",
                ["added"],
                {"longName": "many", "dataType": "matrix", "multi": True},
            ),
            ("setAttr", ["added.many[2]", TYPED_MATRIX], {"type": "matrix"}),
        ],
        [
            ("getAttr", ["added.many[2]"], {}),
            ("getAttr", ["added.many"], {"multiIndices": True}),
        ],
    ),
    (
        "offset parent matrix",
        [("setAttr", ["added.offsetParentMatrix", TYPED_MATRIX], {"type": "matrix"})],
        [
            ("getAttr", ["added.offsetParentMatrix"], {}),
            (
                "xform",
                ["added"],
                {"query": True, "worldSpace": True, "translation": True},
            ),
        ],
    ),
    typed("matrix of a computed plug", "added.matrix", [TYPED_MATRIX], "matrix"),
    typed("vector short of a number", "added.vectors", [1, [7, 8]], "vectorArray"),
    typed("vector of four", "added.vectors", [1, [7, 8, 9, 10]], "vectorArray"),
    typed("vectors short of one", "added.vectors", [3, [7, 8, 9]], "vectorArray"),
    typed("vectors loose", "added.vectors", [2, 7, 8, 9, 1, 2, 3], "vectorArray"),
    typed("vectors with no count", "added.vectors", [[[7, 8, 9]]], "vectorArray"),
    typed("no vectors", "added.vectors", [0], "vectorArray"),
    typed(
        "more vectors than counted",
        "added.vectors",
        [1, [7, 8, 9], [1, 2, 3]],
        "vectorArray",
    ),
    typed("point of three", "added.points", [1, [7, 8, 9]], "pointArray"),
    typed("point of five", "added.points", [1, [7, 8, 9, 1, 5]], "pointArray"),
    (
        "add then set on a default node",
        [
            ("addAttr", ["lambert1"], {"longName": "extra"}),
            ("setAttr", ["lambert1.extra", 2.5], {}),
            ("setAttr", ["lambert1.extra"], {"lock": True}),
        ],
        [
            ("getAttr", ["lambert1.extra"], {}),
            ("getAttr", ["lambert1.extra"], {"lock": True}),
            ("listAttr", ["lambert1"], {"userDefined": True}),
        ],
    ),
    (
        "set two default nodes",
        [
            ("setAttr", ["lambert1.diffuse", 0.25], {}),
            ("setAttr", ["particleCloud1.color", 1, 0.5, 0], {"type": "double3"}),
            ("setAttr", ["lambert1.transparency", 0.5, 0.5, 0.5], {"type": "double3"}),
        ],
        [
            ("getAttr", ["lambert1.diffuse"], {}),
            ("getAttr", ["particleCloud1.color"], {}),
            ("getAttr", ["lambert1.transparency"], {}),
            ("ls", ["lambert1", "particleCloud1"], {}),
        ],
    ),
    (
        "connect to a default node",
        [("connectAttr", ["added.translateX", "lambert1.diffuse"], {})],
        [
            ("listConnections", ["lambert1.diffuse"], {"plugs": True}),
            ("getAttr", ["lambert1.diffuse"], {}),
        ],
    ),
    (
        "set the key of a default node",
        [("setAttr", ["lambert1.diffuse"], {"keyable": False, "channelBox": True})],
        [
            ("getAttr", ["lambert1.diffuse"], {"keyable": True}),
            ("getAttr", ["lambert1.diffuse"], {"channelBox": True}),
        ],
    ),
]


def cut_curve(name, curves, **flags):
    """`cutKey -option curve` on curves, then their keys."""
    flags["option"] = flags.get("option", "curve")
    return (name, [("cutKey", list(curves), flags)], keys(*curves))


def inserted(name, plug, curve, times, *before):
    """Keys inserted on a curve one after the other."""
    edits = list(before)
    for time in times:
        edits.append(("setKeyframe", [plug], {"insert": True, "time": time}))
    return (name, edits, keys(curve))


def fitted(name, curves, **flags):
    flags.update(newStartTime=30, newEndTime=40)
    return (name, [("scaleKey", list(curves), flags)], keys(*curves))


STEP_OUT = (
    "keyTangent",
    ["splineCurve"],
    {"edit": True, "index": (1, 1), "outTangentType": "step"},
)
STEP_IN = (
    "keyTangent",
    ["splineCurve"],
    {"edit": True, "index": (2, 2), "inTangentType": "stepnext"},
)
CASES["curves"] += [
    cut_curve("cut a curve past its ends", ["splineCurve"], time=(0, 30)),
    cut_curve("cut a curve between two keys", ["splineCurve"], time=(6, 8)),
    cut_curve("cut a curve from a key to a key", ["splineCurve"], time=(5, 14)),
    cut_curve("cut a curve to its end", ["splineCurve"], time=("6:",)),
    cut_curve("cut a curve from its start", ["splineCurve"], time=(":6",)),
    cut_curve("cut a curve at one time", ["splineCurve"], time=(7, 7)),
    cut_curve("cut a curve at the time of a key", ["splineCurve"], time=(9, 9)),
    cut_curve("cut a curve by index", ["splineCurve"], index=(1, 3)),
    cut_curve(
        "cut a curve by time and index", ["splineCurve"], time=(2, 30), index=(1, 3)
    ),
    cut_curve("cut a curve after its keys", ["splineCurve"], time=(30, 40)),
    cut_curve("cut a curve before its keys", ["splineCurve"], time=(-9, -2)),
    cut_curve("cut two curves by option", ["splineCurve", "scaledCurve"], time=(2, 12)),
    cut_curve("cut an auto curve by option", ["autoCurve"], time=(2, 6)),
    cut_curve("cut a stepped curve by option", ["stepCurve"], time=(2, 6)),
    cut_curve("cut a driven curve by option", ["driven_translateX"], float=(0.5, 2)),
    cut_curve("cut a timed curve by a float range", ["splineCurve"], float=(2, 12)),
    cut_curve(
        "cut a curve by option and clear", ["splineCurve"], time=(2, 6), clear=True
    ),
    cut_curve("cut a curve of one key by option", ["singleCurve"], time=(2, 12)),
    cut_curve("cut a weighted curve by option", ["weightedSplineCurve"], time=(2, 12)),
    cut_curve(
        "cut by an option Maya lacks", ["splineCurve"], time=(2, 6), option="nope"
    ),
    cut_curve(
        "cut and close the gap", ["splineCurve"], time=(2, 6), option="areaCollapse"
    ),
    inserted(
        "insert a key on a stepnext curve", "stepnext.translateX", "stepnextCurve", [3]
    ),
    inserted(
        "insert a key before a stepped curve", "step.translateX", "stepCurve", [0]
    ),
    inserted(
        "insert a key after a stepped curve", "step.translateX", "stepCurve", [30]
    ),
    inserted(
        "insert a key on a step of a curve",
        "spline.translateX",
        "splineCurve",
        [7],
        STEP_OUT,
    ),
    inserted(
        "insert a key before a step of a curve",
        "spline.translateX",
        "splineCurve",
        [3],
        STEP_OUT,
    ),
    inserted(
        "insert a key after a step of a curve",
        "spline.translateX",
        "splineCurve",
        [11],
        STEP_OUT,
    ),
    inserted(
        "insert a key before a stepnext tangent",
        "spline.translateX",
        "splineCurve",
        [7],
        STEP_IN,
    ),
    inserted(
        "insert a key after an inserted key", "spline.translateX", "splineCurve", [6, 8]
    ),
    inserted(
        "insert a key before an inserted key",
        "spline.translateX",
        "splineCurve",
        [8, 6],
    ),
    inserted(
        "insert a key on a step of a mixed curve",
        "mixed.translateX",
        "mixedCurve",
        [17],
    ),
    inserted(
        "insert a key before a step of a mixed curve",
        "mixed.translateX",
        "mixedCurve",
        [11],
    ),
    fitted(
        "scale two curves from a time on", ["splineCurve", "scaledCurve"], time=("5:",)
    ),
    fitted(
        "scale two curves up to a time", ["splineCurve", "scaledCurve"], time=(":14",)
    ),
    fitted(
        "scale two curves by an open range", ["splineCurve", "scaledCurve"], time=(":",)
    ),
    fitted("scale a curve with no range", ["splineCurve"]),
    fitted(
        "scale two curves from a time past one",
        ["splineCurve", "scaledCurve"],
        time=("18:",),
    ),
]


def scaled_node(name, node, numbers, **flags):
    return (name, [("scale", list(numbers) + [node], flags)], where(node))


CASES["transforms"] += [
    scaled_node(
        "scale a top node in world space", "order0", [2, 3, 4], worldSpace=True
    ),
    scaled_node(
        "scale a top node relative in world space",
        "order0",
        [2, 3, 4],
        worldSpace=True,
        relative=True,
    ),
    scaled_node(
        "scale by one factor in world space", "kid", [2, 2, 2], worldSpace=True
    ),
    scaled_node(
        "scale relative by one factor in world space",
        "kid",
        [2, 2, 2],
        worldSpace=True,
        relative=True,
    ),
    scaled_node(
        "scale by two equal factors in world space", "kid", [2, 2, 3], worldSpace=True
    ),
    (
        "group a loose node in the world",
        [("group", ["loose"], {"name": "grpLW", "world": True})],
        grouped("grpLW", "loose") + where("loose"),
    ),
    (
        "group a loose node relative",
        [("group", ["loose"], {"name": "grpLR", "relative": True})],
        grouped("grpLR", "loose") + where("loose"),
    ),
    (
        "group a node and a loose node",
        [("group", ["kid", "loose"], {"name": "grpKL"})],
        grouped("grpKL", "kid", "loose") + where("kid", "loose"),
    ),
    (
        "parent a loose node to the world",
        [("parent", ["loose"], {"world": True})],
        where("loose"),
    ),
    (
        "parent a loose node under a node",
        [("parent", ["loose", "offset"], {})],
        where("loose"),
    ),
    (
        "parent a node under a loose node",
        [("parent", ["kid", "loose"], {})],
        where("kid"),
    ),
    (
        "group a node and its child",
        [("group", ["pivoted", "offset"], {"name": "grpPO"})],
        grouped("grpPO", "pivoted", "offset") + where("offset"),
    ),
]
CASES["names"] += [
    (
        "track the order of the selection",
        [
            ("selectPref", [], {"trackSelectionOrder": True}),
            ("selectPref", [], {"query": True, "trackSelectionOrder": True}),
            ("selectPref", [], {"trackSelectionOrder": False}),
        ],
        [("selectPref", [], {"query": True, "trackSelectionOrder": True})],
    ),
    (
        "change the selection with its kind",
        [
            ("selectPref", [], {"selectTypeChangeAffectsActive": True}),
            ("selectPref", [], {"query": True, "selectTypeChangeAffectsActive": True}),
            ("selectPref", [], {"selectTypeChangeAffectsActive": False}),
        ],
        [("selectPref", [], {"query": True, "selectTypeChangeAffectsActive": True})],
    ),
    (
        "select components",
        [("selectMode", [], {"component": True})],
        [
            ("selectMode", [], {"query": True, "component": True}),
            ("selectMode", [], {"query": True, "object": True}),
        ],
    ),
    (
        "turn the up axis",
        [
            ("upAxis", [], {"axis": "z"}),
            ("upAxis", [], {"query": True, "axis": True}),
            ("upAxis", [], {"axis": "y"}),
        ],
        [("upAxis", [], {"query": True, "axis": True})],
    ),
]


CREATORS = [
    ("ls", [], {"type": "polyCube"}),
    ("ls", [], {"type": "polyPlane"}),
    ("ls", [], {"type": "polySphere"}),
    ("ls", [], {"type": "makeNurbCircle"}),
]


def fed(*shapes):
    """What comes into shapes."""
    calls = []
    for shape in shapes:
        calls.append(
            (
                "listConnections",
                [shape],
                {"source": True, "destination": False, "plugs": True},
            )
        )
    return calls


def baked(*shapes):
    """What meshes hold once nothing makes them."""
    calls = []
    for shape in shapes:
        calls.append(("xform", [shape[:-5]], {"query": True, "boundingBox": True}))
        calls.append(("getAttr", [shape + ".componentTags"], {"size": True}))
        calls.append(("getAttr", [shape + ".componentTags[0].componentTagName"], {}))
        for flag in ("vertex", "edge", "face", "uvcoord"):
            calls.append(("polyEvaluate", [shape], {flag: True}))
        calls.append(("pointPosition", [shape + ".vtx[3]"], {"local": True}))
        calls.append(
            ("polyListComponentConversion", [shape + ".f[0]"], {"toVertex": True})
        )
    return CREATORS + fed(*shapes) + calls


NO_HISTORY = ("delete", ["made"], {"constructionHistory": True})
CIRCLE_BAKED = [
    ("pointPosition", ["madeShape.cv[2]"], {"local": True}),
    ("getAttr", ["madeShape.tweak"], {}),
    ("getAttr", ["madeShape.spans"], {}),
]
CASES["points"] += [
    (
        "delete the history of a made cube",
        [("polyCube", [], {"name": "made", "width": 2, "height": 3}), NO_HISTORY],
        baked("madeShape"),
    ),
    (
        "delete the history of a made plane",
        [
            ("polyPlane", [], {"name": "made", "subdivisionsX": 2, "subdivisionsY": 3}),
            NO_HISTORY,
        ],
        baked("madeShape"),
    ),
    (
        "delete the history of a made sphere",
        [
            (
                "polySphere",
                [],
                {"name": "made", "subdivisionsAxis": 6, "subdivisionsHeight": 4},
            ),
            NO_HISTORY,
        ],
        baked("madeShape"),
    ),
    (
        "delete the history of a made circle",
        [("circle", [], {"name": "made", "radius": 2}), NO_HISTORY],
        CREATORS + fed("madeShape") + CIRCLE_BAKED,
    ),
    (
        "delete the creator of a mesh",
        [("delete", ["polyCube1"], {})],
        baked("historyShape"),
    ),
    (
        "delete the history by the shape",
        [("delete", ["historyShape"], {"constructionHistory": True})],
        baked("historyShape"),
    ),
    (
        "delete the history under a group",
        [
            ("group", ["history"], {"name": "above"}),
            ("delete", ["above"], {"constructionHistory": True}),
        ],
        baked("historyShape"),
    ),
    (
        "delete the history of a shape of two",
        [
            ("createNode", ["transform"], {"name": "second"}),
            ("createNode", ["mesh"], {"name": "secondShape", "parent": "second"}),
            ("connectAttr", ["polyCube1.output", "secondShape.inMesh"], {}),
            ("delete", ["history"], {"constructionHistory": True}),
        ],
        baked("historyShape") + fed("secondShape"),
    ),
    (
        "delete the history of a driven cube",
        [
            ("connectAttr", ["plainCube.translateX", "polyCube1.height"], {}),
            ("delete", ["history"], {"constructionHistory": True}),
        ],
        baked("historyShape"),
    ),
    (
        "delete the history of a skinned mesh",
        [("delete", ["skinned"], {"constructionHistory": True})],
        CREATORS + fed("skinnedShape"),
    ),
    (
        "duplicate a made cube",
        [("polyCube", [], {"name": "made"}), ("duplicate", ["made"], {})],
        baked("made1Shape") + fed("madeShape"),
    ),
    (
        "duplicate a made circle",
        [("circle", [], {"name": "made"}), ("duplicate", ["made"], {})],
        CREATORS
        + fed("madeShape", "made1Shape")
        + [
            ("pointPosition", ["made1Shape.cv[2]"], {"local": True}),
            ("getAttr", ["made1Shape.tweak"], {}),
        ],
    ),
]


def iced(*names):
    """The placing values of transforms, and the points of the curves right
    under them."""
    calls = []
    for name in names:
        for attribute in (
            "translate",
            "rotate",
            "scale",
            "shear",
            "rotatePivot",
            "scalePivot",
            "rotatePivotTranslate",
            "scalePivotTranslate",
        ):
            calls.append(("getAttr", [name + "." + attribute], {}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "matrix": True})
        )
    return calls


def points_of(*curves):
    calls = []
    for name in curves:
        for index in (0, 2):
            plug = "%s.cv[%d]" % (name, index)
            calls.append(("pointPosition", [plug], {"local": True}))
            calls.append(("pointPosition", [plug], {"world": True}))
    return calls


def placed_wavy(*more):
    return [
        ("setAttr", ["wavy.translate", 1, 2, 3], {}),
        ("setAttr", ["wavy.rotate", 10, 20, 30], {}),
        ("setAttr", ["wavy.scale", 2, 3, 4], {}),
    ] + list(more)


def freeze(node, **flags):
    flags["apply"] = True
    return ("makeIdentity", [node], flags)


CORNERS = [(0, 0, 0), (1, 0, 0), (1, 2, 0), (1, 2, 3)]
FAMILY = [
    ("createNode", ["transform"], {"name": "upper"}),
    ("setAttr", ["upper.translate", 1, 2, 3], {}),
    ("setAttr", ["upper.rotate", 10, 20, 30], {}),
    ("setAttr", ["upper.scale", 2, 3, 4], {}),
    ("curve", [], {"name": "kidCurve", "degree": 1, "point": CORNERS}),
    ("parent", ["kidCurve", "upper"], {"relative": True}),
    ("setAttr", ["kidCurve.translate", 4, 5, 6], {}),
    ("setAttr", ["kidCurve.rotate", 40, 50, 60], {}),
    ("setAttr", ["kidCurve.scale", 1.5, 2.5, 0.5], {}),
    ("createNode", ["transform"], {"name": "hollow", "parent": "upper"}),
    ("setAttr", ["hollow.translate", 7, 8, 9], {}),
    ("setAttr", ["hollow.rotate", 15, 25, 35], {}),
    ("curve", [], {"name": "lowCurve", "degree": 1, "point": CORNERS}),
    ("parent", ["lowCurve", "kidCurve"], {"relative": True}),
    ("setAttr", ["lowCurve.translate", -1, -2, -3], {}),
    ("setAttr", ["lowCurve.rotate", 5, 6, 7], {}),
]
FAMILY_STATE = iced("upper", "kidCurve", "hollow", "lowCurve") + points_of(
    "kidCurve", "lowCurve"
)
WAVY_STATE = iced("wavy") + points_of("wavy")
CASES["points"] += [
    (
        "freeze the rotation of a placed curve",
        placed_wavy(freeze("wavy", rotate=True)),
        WAVY_STATE,
    ),
    (
        "freeze the scale of a placed curve",
        placed_wavy(freeze("wavy", scale=True)),
        WAVY_STATE,
    ),
    (
        "freeze the translation of a placed curve",
        placed_wavy(freeze("wavy", translate=True)),
        WAVY_STATE,
    ),
    (
        "freeze the translation and rotation of a placed curve",
        placed_wavy(freeze("wavy", translate=True, rotate=True)),
        WAVY_STATE,
    ),
    (
        "freeze the rotation and scale of a placed curve",
        placed_wavy(freeze("wavy", rotate=True, scale=True)),
        WAVY_STATE,
    ),
    (
        "freeze the translation of a curve with pivots",
        placed_wavy(
            ("setAttr", ["wavy.rotatePivot", 0.5, 0.25, 1], {}),
            ("setAttr", ["wavy.scalePivot", -1, 2, 0.5], {}),
            freeze("wavy", translate=True),
        ),
        WAVY_STATE,
    ),
    (
        "freeze the scale of a curve with pivots",
        placed_wavy(
            ("setAttr", ["wavy.rotatePivot", 0.5, 0.25, 1], {}),
            ("setAttr", ["wavy.scalePivot", -1, 2, 0.5], {}),
            freeze("wavy", scale=True),
        ),
        WAVY_STATE,
    ),
    (
        "freeze a placed curve with pivots",
        placed_wavy(
            ("setAttr", ["wavy.rotatePivot", 0.5, 0.25, 1], {}),
            ("setAttr", ["wavy.scalePivot", -1, 2, 0.5], {}),
            freeze("wavy"),
        ),
        WAVY_STATE,
    ),
    (
        "freeze the translation of a sheared curve",
        placed_wavy(
            ("setAttr", ["wavy.shear", 0.1, 0.2, 0.3], {}),
            freeze("wavy", translate=True),
        ),
        WAVY_STATE,
    ),
    (
        "freeze with the joint orient flag",
        placed_wavy(freeze("wavy", jointOrient=True)),
        WAVY_STATE,
    ),
    (
        "freeze a locked translation",
        placed_wavy(
            ("setAttr", ["wavy.translateY"], {"lock": True}),
            freeze("wavy", translate=True),
        ),
        WAVY_STATE,
    ),
    ("freeze a node with curves under it", FAMILY + [freeze("upper")], FAMILY_STATE),
    (
        "freeze the translation of a node with curves under it",
        FAMILY + [freeze("upper", translate=True)],
        FAMILY_STATE,
    ),
    (
        "freeze the rotation of a node with curves under it",
        FAMILY + [freeze("upper", rotate=True)],
        FAMILY_STATE,
    ),
    (
        "freeze the scale of a node with curves under it",
        FAMILY + [freeze("upper", scale=True)],
        FAMILY_STATE,
    ),
    ("freeze a curve under a placed node", FAMILY + [freeze("kidCurve")], FAMILY_STATE),
]


def seated(*names):
    """Where transforms are and the values that place them, with the
    transforms of the scene."""
    calls = [("ls", [], {"type": "transform", "long": True})]
    for name in names:
        calls.append(("xform", [name], {"query": True, "matrix": True}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "matrix": True})
        )
        for attribute in (
            "translate",
            "rotate",
            "scale",
            "shear",
            "rotateAxis",
            "rotatePivot",
            "scalePivot",
            "rotatePivotTranslate",
            "scalePivotTranslate",
        ):
            calls.append(("getAttr", [name + "." + attribute], {}))
    return calls


def jointed_at(*names):
    """Where joints are, their orient and what drives their inverse scale."""
    calls = seated(*names)
    for name in names:
        calls.append(("getAttr", [name + ".jointOrient"], {}))
        calls.append(("getAttr", [name + ".inverseScale"], {}))
        calls.append(
            (
                "listConnections",
                [name + ".inverseScale"],
                {"plugs": True, "source": True, "destination": False},
            )
        )
    return calls


def boxed(*names):
    calls = []
    for name in names:
        calls.append(("xform", [name], {"query": True, "boundingBox": True}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "boundingBox": True})
        )
    return calls


def bone(name, parent=None, **values):
    """A joint made with `createNode`, which connects no inverse scale."""
    flags = {"name": name}
    if parent is not None:
        flags["parent"] = parent
    calls = [create("joint", **flags)]
    for attribute, numbers in sorted(values.items()):
        calls.append(set_attr(name + "." + attribute, *numbers))
    return calls


# A parent that scales and shears, and a node of rotate order xzy under it
FRAMED = turned(
    "frame", (0.3, 0.5, -0.2), 0, scale=(1.5, 0.5, 2.0), shear=(0.3, -0.2, 0.4)
) + turned("spun", (0.4, -0.9, 2.1), 3, parent="frame")
TURNS = []
for label, flags in (
    ("relative in world space", {"relative": True, "worldSpace": True}),
    (
        "relative in world space, xyz angles",
        {"relative": True, "worldSpace": True, "forceOrderXYZ": True},
    ),
    ("relative, xyz angles", {"relative": True, "forceOrderXYZ": True}),
    ("xyz angles", {"forceOrderXYZ": True}),
    ("in world space, xyz angles", {"worldSpace": True, "forceOrderXYZ": True}),
    (
        "relative in object space, xyz angles",
        {"relative": True, "objectSpace": True, "forceOrderXYZ": True},
    ),
):
    TURNS.append(
        (
            "rotate under a sheared parent, " + label,
            FRAMED + [("rotate", [1.1, -0.7, 2.3, "spun"], flags)],
            seated("spun"),
        )
    )
CASES["transforms"] += TURNS
CASES["transforms"] += [
    (
        "rotate a joint relative in world space",
        turned("frame", (0.3, 0.5, -0.2), 0, scale=(1.5, 0.5, 2.0))
        + bone("spoke", "frame", jointOrient=(0.5, -0.3, 0.8), rotate=(0.2, 0.4, -0.6))
        + [
            (
                "rotate",
                [1.1, -0.7, 2.3, "spoke"],
                {"relative": True, "worldSpace": True},
            )
        ],
        jointed_at("spoke"),
    ),
    (
        "rotate relative in world space under an offset parent matrix",
        [
            (
                "rotate",
                [1.1, -0.7, 2.3, "offset"],
                {"relative": True, "worldSpace": True},
            )
        ],
        seated("offset"),
    ),
    (
        "group a chain of joints",
        [("group", ["root"], {"name": "grpChain"})],
        grouped("grpChain", "root") + boxed("root", "elbow", "tip", "grpChain"),
    ),
    (
        "group joints of several sizes",
        bone("thick", translate=(10, 20, 30), radius=(2.0,))
        + bone("thin", translate=(-40, 5, 60), radius=(0.5,))
        + bone("end", "thin", translate=(15, 0, 0), radius=(3.0,))
        + [("group", ["thick", "thin"], {"name": "grpSizes"})],
        grouped("grpSizes", "thick", "thin") + boxed("thick", "thin", "end"),
    ),
    (
        "group a hidden node with another",
        turned("shown", (0.1, 0.2, 0.3), 0, translate=(10, 20, 30))
        + turned("unseen", (0.5, 0.1, 0.9), 0, translate=(-50, 80, 20))
        + [
            set_attr("unseen.visibility", False),
            ("group", ["shown", "unseen"], {"name": "grpSeen"}),
        ],
        grouped("grpSeen", "shown", "unseen"),
    ),
    (
        "group a hidden node",
        turned("unseen", (0.5, 0.1, 0.9), 0, translate=(-50, 80, 20))
        + [
            set_attr("unseen.visibility", False),
            ("group", ["unseen"], {"name": "grpUnseen"}),
        ],
        grouped("grpUnseen", "unseen"),
    ),
    (
        "group a node with pivots under another parent",
        [("group", ["pivoted"], {"name": "grpPivots", "parent": "order1"})],
        grouped("grpPivots", "pivoted") + seated("pivoted"),
    ),
    (
        "group a joint to the world",
        [("group", ["elbow"], {"name": "grpWorld", "world": True})],
        grouped("grpWorld", "elbow") + jointed_at("elbow"),
    ),
    (
        "parent a node with pivots keeping the place",
        FRAMED + [parent("pivoted", "spun")],
        seated("pivoted"),
    ),
    (
        "parent a node with pivots and a rotate axis to the world",
        FRAMED
        + turned(
            "axed",
            (0.4, 1.9, -2.6),
            0,
            parent="spun",
            rotateAxis=(0.3, -0.5, 0.7),
            rotatePivot=(1, 2, 3),
            scalePivot=(-2, 4, 1),
            scale=(1.2, 0.8, 1.5),
        )
        + [parent("axed", world=True)],
        seated("axed"),
    ),
    (
        "parent a joint to the world, scale above it",
        [parent("tip", world=True)],
        jointed_at("tip"),
    ),
    (
        "parent a joint under a joint",
        bone("upper", translate=(10, 20, 30), rotate=(0.3, 0.5, -0.2))
        + bone(
            "lower",
            translate=(-4, 5, 6),
            rotate=(0.1, -0.4, 0.9),
            jointOrient=(0.5, 0.2, -0.3),
        )
        + [parent("lower", "upper")],
        jointed_at("lower"),
    ),
    (
        "parent a joint under a joint then to the world",
        bone("upper", translate=(10, 20, 30), rotate=(0.3, 0.5, -0.2))
        + bone(
            "lower",
            translate=(-4, 5, 6),
            rotate=(0.1, -0.4, 0.9),
            jointOrient=(0.5, 0.2, -0.3),
        )
        + [parent("lower", "upper"), parent("lower", world=True)],
        jointed_at("lower"),
    ),
    (
        "parent a joint under a joint, no inverse scale",
        bone("upper", translate=(10, 20, 30), rotate=(0.3, 0.5, -0.2))
        + bone("lower", translate=(-4, 5, 6), rotate=(0.1, -0.4, 0.9))
        + [parent("lower", "upper", noInvScale=True)],
        jointed_at("lower"),
    ),
    (
        "parent a joint under a joint, relative",
        bone("upper", translate=(10, 20, 30), rotate=(0.3, 0.5, -0.2))
        + bone("lower", translate=(-4, 5, 6), rotate=(0.1, -0.4, 0.9))
        + [parent("lower", "upper", relative=True)],
        jointed_at("lower"),
    ),
    (
        "parent a joint under a scaled joint",
        bone("upper", translate=(10, 20, 30), rotate=(0.3, 0.5, -0.2), scale=(2, 2, 2))
        + bone("lower", translate=(-4, 5, 6), rotate=(0.1, -0.4, 0.9))
        + [parent("lower", "upper")],
        jointed_at("lower") + seated("transform1"),
    ),
]
CASES["curves"] += [
    (
        "scale keys in time by a half about a pivot",
        [("scaleKey", ["linearCurve"], {"timeScale": 0.5, "timePivot": 7.5})],
        SCALED_KEYS,
    ),
    (
        "scale keys of a range in time",
        [
            (
                "scaleKey",
                ["linearCurve"],
                {"time": (5, 14), "timeScale": 1.5, "timePivot": 5.0},
            )
        ],
        SCALED_KEYS,
    ),
    (
        "mirror and scale keys in time",
        [("scaleKey", ["linearCurve"], {"timeScale": -2.0, "timePivot": 5.0})],
        SCALED_KEYS,
    ),
    (
        "scale keys into a new range and in value",
        [
            (
                "scaleKey",
                ["linearCurve"],
                {
                    "newStartTime": 2,
                    "newEndTime": 30,
                    "valueScale": 2.0,
                    "valuePivot": 1.0,
                },
            )
        ],
        SCALED_KEYS,
    ),
]
CASES["points"] += [
    (
        "the box of a locator in millimetres",
        [
            ("spaceLocator", [], {"name": "marker"}),
            set_attr("markerShape.localPosition", 1, 2, 3),
            set_attr("marker.translate", 10, 20, 30),
        ],
        boxed("marker") + [("exactWorldBoundingBox", ["marker"], {})],
    ),
    (
        "the box of a locator with a scale of its own",
        [
            ("spaceLocator", [], {"name": "marker"}),
            set_attr("markerShape.localScale", 20, 30, 40),
            ("group", ["marker"], {"name": "grpMarker"}),
        ],
        boxed("marker") + grouped("grpMarker", "marker"),
    ),
]


# The closest node above the nodes of a group
SHARED = [
    (
        "group nodes under different parents",
        FRAMED
        + turned("deep", (0.1, 0.2, 0.3), 0, parent="spun", translate=(10, 20, 30))
        + turned("flank", (0.5, 0.1, 0.9), 0, parent="frame", translate=(-5, 8, 2))
        + [("group", ["deep", "flank"], {"name": "grpShared"})],
        grouped("grpShared", "deep", "flank") + seated("deep", "flank"),
    ),
]
CASES["transforms"] += SHARED


def roped(*flat):
    """The points of the curve `rope` in its own space and in the world."""
    calls = []
    for space in ("objectSpace", "worldSpace"):
        calls.append(
            ("xform", ["rope.cv[*]"], {"query": True, space: True, "translation": True})
        )
    for index in (0, 3):
        plug = "rope.cv[%d]" % index
        calls.append(("pointPosition", [plug], {"local": True}))
        calls.append(("pointPosition", [plug], {"world": True}))
    calls.append(("getAttr", ["rope.translate"], {}))
    return calls + list(flat)


# A curve under a transform that turns and scales it, with pivots
ROPE = [
    (
        "curve",
        [],
        {
            "name": "rope",
            "degree": 3,
            "point": [(0, 0, 0), (10, 20, 0), (30, 20, 10), (40, 0, 20), (60, -10, 30)],
        },
    ),
    set_attr("rope.translate", 50, -30, 20),
    set_attr("rope.rotate", 20, 40, -30),
    set_attr("rope.scale", 2, 0.5, 1.5),
    set_attr("rope.rotatePivot", 10, 10, 10),
    set_attr("rope.scalePivot", -10, 5, 20),
]
ROPED = []
for label, command, numbers, points, flags in (
    ("scale the points of a curve", "scale", (2, 3, 4), "rope.cv[*]", {}),
    (
        "scale control points, relative",
        "scale",
        (-1, -1, -1),
        "rope.cp[*]",
        {"relative": True},
    ),
    (
        "scale some points of a curve in the world",
        "scale",
        (2, 3, 4),
        "rope.cv[1:3]",
        {"relative": True, "worldSpace": True},
    ),
    (
        "scale the points of a curve about a point",
        "scale",
        (2, 3, 4),
        "rope.cv[*]",
        {"relative": True, "pivot": (10, 20, 30)},
    ),
    (
        "move the points of a curve to one place",
        "move",
        (10, 20, 30),
        "rope.cv[1:2]",
        {},
    ),
    (
        "move a point of a curve to a place of its own space",
        "move",
        (10, 20, 30),
        "rope.cp[0]",
        {"objectSpace": True},
    ),
    (
        "move the points of a curve, relative",
        "move",
        (10, 20, 30),
        "rope.cv[*]",
        {"relative": True},
    ),
    (
        "move a point of a curve along its own axes",
        "move",
        (10, 20, 30),
        "rope.cp[0]",
        {"relative": True, "objectSpace": True},
    ),
    ("rotate the points of a curve", "rotate", (30, 40, 50), "rope.cv[*]", {}),
    (
        "rotate some points of a curve in the world",
        "rotate",
        (30, 40, 50),
        "rope.cv[1:3]",
        {"relative": True, "worldSpace": True},
    ),
    (
        "rotate the points of a curve about a point",
        "rotate",
        (30, 40, 50),
        "rope.cv[*]",
        {"relative": True, "pivot": (10, 20, 30)},
    ),
):
    ROPED.append((label, ROPE + [(command, list(numbers) + [points], flags)], roped()))
CASES["points"] += ROPED


def boned(name, scale=(1.5, 0.5, 2.0)):
    """A joint under a turned and scaled joint whose scale it does not follow."""
    root = name + "Root"
    calls = bone(root, translate=(1, 2, 3), rotate=(20, -30, 40), scale=scale)
    calls += bone(
        name,
        root,
        translate=(4, -2, 5),
        rotate=(10, 50, -20),
        jointOrient=(30, -10, 15),
    )
    return calls + [connect(root + ".scale", name + ".inverseScale")]


def held_by(node, constraint, kind):
    """What a constraint gives a node, with the offsets it keeps per target."""
    calls = constrained(node, constraint, kind)
    if kind == "parentConstraint":
        for attribute in ("targetOffsetTranslate", "targetOffsetRotate"):
            calls.append(("getAttr", ["%s.target[0].%s" % (constraint, attribute)], {}))
    return calls


# A joint with a joint orient, alone, and what moves the target afterwards
LONE = bone(
    "lone", translate=(3, 1, -2), rotate=(15, -40, 25), jointOrient=(40, 20, -35)
)
LED = [
    set_attr("leader.translate", 3.5, -7.25, 11),
    set_attr("leader.rotate", 35, -80, 140),
]
JOINTED = []
for kind in ("point", "orient", "parent", "scale", "aim"):
    command = kind + "Constraint"
    JOINTED.append(
        (
            "%s constrain a joint" % kind,
            LONE + [(command, ["leader", "lone"], {})] + LED,
            held_by("lone", "lone_%s1" % command, command),
        )
    )
    JOINTED.append(
        (
            "%s constrain a joint under a scaled joint, keeping its offset" % kind,
            boned("limb")
            + [(command, ["leader", "limb"], {"maintainOffset": True})]
            + LED,
            held_by("limb", "limb_%s1" % command, command),
        )
    )
    JOINTED.append(
        (
            "%s constrain to a joint under a scaled joint" % kind,
            boned("limb")
            + driven("pulled")
            + [
                (command, ["limb", "pulled"], {"maintainOffset": True}),
                set_attr("limb.rotate", 35, -80, 140),
                set_attr("limb.translate", 3.5, -7.25, 11),
            ],
            held_by("pulled", "pulled_%s1" % command, command),
        )
    )
JOINTED += [
    (
        "aim constrain with no world up",
        driven("pulled")
        + [("aimConstraint", ["leader", "pulled"], {"worldUpType": "none"})]
        + LED,
        held_by("pulled", "pulled_aimConstraint1", "aimConstraint"),
    ),
    (
        "aim constrain a joint with no world up, keeping its offset",
        LONE
        + [
            (
                "aimConstraint",
                ["leader", "lone"],
                {"worldUpType": "none", "maintainOffset": True, "aimVector": (0, 1, 0)},
            )
        ]
        + LED,
        held_by("lone", "lone_aimConstraint1", "aimConstraint"),
    ),
    (
        "parent constrain a joint to a joint",
        boned("limb")
        + bone(
            "grip", translate=(-6, 3, 2), rotate=(70, 10, -45), jointOrient=(5, 60, 20)
        )
        + [("parentConstraint", ["limb", "grip"], {"maintainOffset": True})]
        + [set_attr("limbRoot.rotate", 50, 20, -10)],
        held_by("grip", "grip_parentConstraint1", "parentConstraint"),
    ),
]
CASES["rig"] += JOINTED


def frozen(mesh, *joints):
    """Where a frozen mesh and frozen joints are, their values and points."""
    calls = []
    if mesh:
        calls += iced(mesh)
        for space in ("objectSpace", "worldSpace"):
            calls.append(
                (
                    "xform",
                    [mesh + ".vtx[*]"],
                    {"query": True, space: True, "translation": True},
                )
            )
        calls.append(("polyEvaluate", [mesh], {"boundingBox": True}))
    for name in joints:
        for attribute in ("translate", "rotate", "scale", "jointOrient"):
            calls.append(("getAttr", [name + "." + attribute], {}))
        calls.append(
            ("xform", [name], {"query": True, "worldSpace": True, "matrix": True})
        )
    return calls


# A cube made with no history, then placed
BLOCK = [
    (
        "polyCube",
        [],
        {"name": "block", "constructionHistory": False, "width": 20, "height": 30},
    ),
    set_attr("block.translate", 50, -30, 20),
    set_attr("block.rotate", 20, 40, -30),
    set_attr("block.scale", 2, 0.5, 1.5),
]
# Three joints in a chain, turned and scaled
CHAIN = (
    bone("thigh", translate=(10, 20, 30), rotate=(10, 20, 30))
    + bone(
        "shin",
        "thigh",
        translate=(50, 10, -20),
        rotate=(-40, 15, 25),
        jointOrient=(30, -10, 15),
        scale=(2, 0.5, 1.5),
    )
    + bone("foot", "shin", translate=(30, 20, -30), rotate=(5, 10, 15))
)
CASES["rig"] += [
    (
        "freeze a chain of joints",
        CHAIN + [("makeIdentity", ["thigh"], {"apply": True})],
        frozen(None, "thigh", "shin", "foot"),
    ),
    (
        "freeze the rotation of a joint",
        CHAIN + [("makeIdentity", ["shin"], {"apply": True, "rotate": True})],
        frozen(None, "thigh", "shin", "foot"),
    ),
    (
        "freeze the scale of a joint",
        CHAIN + [("makeIdentity", ["shin"], {"apply": True, "scale": True})],
        frozen(None, "thigh", "shin", "foot"),
    ),
    (
        "freeze the translation of a joint",
        CHAIN + [("makeIdentity", ["shin"], {"apply": True, "translate": True})],
        frozen(None, "thigh", "shin", "foot"),
    ),
]
FROZEN_MESHES = [
    (
        "freeze a mesh",
        BLOCK + [("makeIdentity", ["block"], {"apply": True})],
        frozen("block"),
    ),
    (
        "freeze the rotation of a mesh with pivots",
        BLOCK
        + [
            set_attr("block.rotatePivot", 10, 10, 10),
            set_attr("block.scalePivot", -10, 5, 20),
            ("makeIdentity", ["block"], {"apply": True, "rotate": True}),
        ],
        frozen("block"),
    ),
    (
        "freeze the scale of a mesh, keeping its normals",
        BLOCK
        + [
            (
                "makeIdentity",
                ["block"],
                {"apply": True, "scale": True, "preserveNormals": True},
            )
        ],
        frozen("block"),
    ),
]
CASES["points"] += FROZEN_MESHES


def sheeted():
    """The control points of the surface `sheet` in its own space and in the world."""
    calls = []
    for space in ("objectSpace", "worldSpace"):
        calls.append(
            (
                "xform",
                ["sheet.cv[*][*]"],
                {"query": True, space: True, "translation": True},
            )
        )
    calls.append(("xform", ["sheet.cv[0:1][2]"], {"query": True, "translation": True}))
    return calls


CASES["points"] += [
    (
        "move the vertices of a mesh",
        BLOCK + [("move", [10, 20, 30, "block.vtx[*]"], {"relative": True})],
        frozen("block"),
    ),
    (
        "move some vertices of a mesh to a place",
        BLOCK + [("move", [10, 20, 30, "block.vtx[1:3]"], {})],
        frozen("block"),
    ),
    (
        "rotate some vertices of a mesh",
        BLOCK + [("rotate", [30, 40, 50, "block.vtx[0:2]"], {})],
        frozen("block"),
    ),
    (
        "scale the vertices of a mesh about a point",
        BLOCK
        + [
            (
                "scale",
                [2, 3, 4, "block.vtx[*]"],
                {"relative": True, "pivot": (10, 20, 30)},
            )
        ],
        frozen("block"),
    ),
    (
        "move vertices of a mesh twice",
        BLOCK
        + [
            (
                "move",
                [10, 20, 30, "block.vtx[2:5]"],
                {"relative": True, "objectSpace": True},
            ),
            (
                "scale",
                [2, 3, 4, "block.vtx[*]"],
                {"relative": True, "worldSpace": True},
            ),
        ],
        frozen("block"),
    ),
    (
        "freeze a mesh with moved vertices",
        BLOCK
        + [
            ("move", [10, 20, 30, "block.vtx[1:2]"], {"relative": True}),
            ("makeIdentity", ["block"], {"apply": True}),
        ],
        frozen("block"),
    ),
    (
        "move control points of a surface",
        [("move", [0, 5, 0, "sheet.cv[1][*]"], {"relative": True})],
        sheeted(),
    ),
    (
        "scale the control points of a surface",
        [("scale", [2, 3, 4, "sheet.cv[*][*]"], {})],
        sheeted(),
    ),
    (
        "rotate control points of a surface in the world",
        [
            (
                "rotate",
                [30, 40, 50, "sheet.cv[0:1][2]"],
                {"relative": True, "worldSpace": True},
            )
        ],
        sheeted(),
    ),
]


def drivers_into(*plugs):
    """What drives plugs."""
    calls = []
    for plug in plugs:
        calls.append(
            (
                "listConnections",
                [plug],
                {"source": True, "destination": False, "plugs": True},
            )
        )
    return calls


# A shape something else than its geometry drives
SEEN_BLOCK = [
    ("setKeyframe", ["blockShape.visibility"], {"time": 1, "value": 0}),
    ("setKeyframe", ["blockShape.visibility"], {"time": 5, "value": 1}),
    ("createDisplayLayer", ["blockShape"], {"name": "shown", "noRecurse": True}),
]
MADE_BLOCK = ("polyCube", [], {"name": "block", "width": 20, "height": 30})
SPOT = [
    ("spaceLocator", [], {"name": "spot"}),
    set_attr("spotShape.localPosition", 10, 20, 30),
    set_attr("spotShape.localScale", 2, 3, 4),
    set_attr("spot.translate", 50, 60, 70),
    set_attr("spot.rotate", 10, 20, 30),
    set_attr("spot.scale", 2, 0.5, 1.5),
]
SPOTTED = iced("spot") + [
    ("getAttr", ["spotShape.localPosition"], {}),
    ("getAttr", ["spotShape.localScale"], {}),
]
OVER = [
    ("createNode", ["transform"], {"name": "over"}),
    ("parent", ["block", "over"], {"relative": True}),
    set_attr("over.rotate", 35, -20, 50),
    set_attr("over.scale", 2, 0.5, 1.5),
]
CASES["points"] += [
    (
        "delete the history of a cube seen by keys",
        [MADE_BLOCK]
        + SEEN_BLOCK
        + [("delete", ["block"], {"constructionHistory": True})],
        drivers_into(
            "blockShape.visibility", "blockShape.drawOverride", "blockShape.inMesh"
        )
        + [("ls", [], {"type": "polyCube"}), ("ls", [], {"type": "displayLayer"})],
    ),
    (
        "duplicate a cube seen by keys",
        [BLOCK[0]] + SEEN_BLOCK + [("duplicate", ["block"], {"name": "copied"})],
        drivers_into("copiedShape.visibility", "copiedShape.drawOverride")
        + [
            ("getAttr", ["copiedShape.visibility"], {}),
            ("polyEvaluate", ["copied"], {"vertex": True}),
            ("xform", ["copied.vtx[*]"], {"query": True, "translation": True}),
        ],
    ),
    (
        "duplicate a node in a layer",
        [
            BLOCK[0],
            ("createDisplayLayer", ["block"], {"name": "shown", "noRecurse": True}),
            ("duplicate", ["block"], {"name": "copied"}),
        ],
        drivers_into("copied.drawOverride", "copiedShape.drawOverride"),
    ),
    ("freeze a locator", SPOT + [("makeIdentity", ["spot"], {"apply": True})], SPOTTED),
    (
        "freeze a group with a locator",
        SPOT
        + [
            ("group", ["spot"], {"name": "held"}),
            set_attr("held.scale", 2, 3, 4),
            ("makeIdentity", ["held"], {"apply": True, "scale": True, "rotate": True}),
        ],
        SPOTTED + iced("held"),
    ),
    (
        "freeze a cube with history",
        [MADE_BLOCK, ("makeIdentity", ["block"], {"apply": True})],
        iced("block") + drivers_into("blockShape.inMesh"),
    ),
    (
        "freeze an instance",
        BLOCK
        + [
            ("instance", ["block"], {"name": "twin"}),
            ("makeIdentity", ["block"], {"apply": True}),
        ],
        iced("block"),
    ),
    (
        "move vertices two names share",
        BLOCK
        + [("move", [10, 0, 0, "block.vtx[0]", "block.vtx[0:3]"], {"relative": True})],
        frozen("block"),
    ),
    (
        "move a mesh and its vertices",
        BLOCK + [("move", [10, 0, 0, "block", "block.vtx[0:1]"], {"relative": True})],
        frozen("block"),
    ),
    (
        "move vertices in the space of the parent",
        BLOCK
        + OVER
        + [
            (
                "move",
                [10, 20, 30, "block.vtx[*]"],
                {"relative": True, "localSpace": True},
            )
        ],
        frozen("block"),
    ),
    (
        "rotate vertices under a turned parent",
        BLOCK + OVER + [("rotate", [30, 40, 50, "block.vtx[*]"], {"relative": True})],
        frozen("block"),
    ),
    (
        "move a vertex whose tweak is connected",
        BLOCK
        + [
            ("createNode", ["transform"], {"name": "over"}),
            connect("over.translate", "blockShape.pnts[0]"),
            ("move", [10, 0, 0, "block.vtx[0:1]"], {"relative": True}),
        ],
        frozen("block"),
    ),
]
TWO = [
    ("createNode", ["transform"], {"name": "pat1"}),
    ("createNode", ["transform"], {"name": "pat2"}),
]
PATTERN = [
    ("ls", ["pat*"], {"type": "animCurve"}),
    (
        "keyframe",
        ["pat1.translateX"],
        {"query": True, "timeChange": True, "valueChange": True},
    ),
    (
        "keyframe",
        ["pat2.translateX"],
        {"query": True, "timeChange": True, "valueChange": True},
    ),
]
CASES["curves"] += [
    (
        "key the nodes of a pattern",
        TWO + [("setKeyframe", ["pat*"], {"time": 3, "value": 2})],
        PATTERN,
    ),
    (
        "key a plug of the nodes of a pattern",
        TWO
        + [
            ("setKeyframe", ["pat?.translateX"], {"time": 3, "value": 2}),
            ("setKeyframe", ["pat*"], {"time": 5, "attribute": "translateX"}),
        ],
        PATTERN,
    ),
    (
        "cut the keys of a pattern",
        TWO
        + [
            ("setKeyframe", ["pat?.translateX"], {"time": 3, "value": 2}),
            ("setKeyframe", ["pat?.translateX"], {"time": 5, "value": 4}),
            ("cutKey", ["pat*"], {"attribute": "translateX", "time": (5, 5)}),
        ],
        PATTERN,
    ),
    (
        "bake a node with a locked plug",
        TWO
        + [
            connect("pat1.translate", "pat2.translate"),
            disconnect("pat1.translate", "pat2.translate"),
            connect("pat1.translateX", "pat2.translateX"),
            connect("pat1.translateY", "pat2.translateY"),
            set_attr("pat2.translateX", lock=True),
            ("bakeResults", ["pat2"], {"time": (1, 3)}),
        ],
        drivers_into("pat2.translateX", "pat2.translateY"),
    ),
    (
        "cut a curve with no keys by option",
        TWO
        + [
            ("createNode", ["animCurveTL"], {"name": "bare"}),
            connect("bare.output", "pat1.translateX"),
            ("cutKey", ["pat1"], {"option": "curve", "time": (1, 5)}),
        ],
        drivers_into("pat1.translateX") + [("ls", ["bare"], {})],
    ),
]
COPIED_KEYS = [
    (
        "duplicate keyed nodes",
        [
            ("createNode", ["transform"], {"name": "pat1"}),
            ("setKeyframe", ["pat1.translateX"], {"time": 1, "value": 5}),
            ("setKeyframe", ["pat1.visibility"], {"time": 1, "value": 0}),
            ("camera", [], {"name": "cam"}),
            ("setKeyframe", ["camShape1.focalLength"], {"time": 1, "value": 30.0}),
            # A copy takes the values Maya worked out last
            ("getAttr", ["pat1.translateX"], {}),
            ("getAttr", ["pat1.visibility"], {}),
            ("getAttr", ["camShape1.focalLength"], {}),
            ("duplicate", ["pat1"], {"name": "copied"}),
            ("duplicate", ["cam1"], {"name": "copied_cam"}),
        ],
        [
            ("getAttr", ["copied.translateX"], {}),
            ("getAttr", ["copied.visibility"], {}),
            ("getAttr", ["copied_camShape.focalLength"], {}),
            ("listConnections", ["copied"], {}),
        ],
    ),
]
CASES["curves"] += COPIED_KEYS


def hidden_block(*calls):
    """A cube whose shape is hidden, by a key or by itself."""
    return [MADE_BLOCK] + list(calls)


HIDDEN = [
    ("listHistory", ["block"], {}),
    ("listHistory", ["blockShape"], {}),
    ("xform", ["block"], {"query": True, "boundingBox": True}),
]
CASES["points"] += [
    (
        "list the history of a shape keyed off",
        hidden_block(
            ("setKeyframe", ["blockShape.visibility"], {"time": 1, "value": 0})
        ),
        HIDDEN,
    ),
    (
        "list the history of a hidden shape",
        hidden_block(set_attr("blockShape.visibility", False)),
        HIDDEN,
    ),
    (
        "list the history under a hidden transform",
        hidden_block(set_attr("block.visibility", False)),
        HIDDEN,
    ),
    (
        "move a mesh and its vertices to a place",
        BLOCK
        + [("move", [10, 20, 30, "block.vtx[0:1]", "block"], {"worldSpace": True})],
        frozen("block"),
    ),
    (
        "rotate a mesh and its vertices",
        BLOCK + [("rotate", [0, 0, 90, "block", "block.vtx[0:1]"], {"relative": True})],
        frozen("block"),
    ),
    (
        "scale a mesh and its vertices",
        BLOCK + [("scale", [2, 3, 4, "block", "block.vtx[0:1]"], {"relative": True})],
        frozen("block"),
    ),
    (
        "rotate vertices about the world through a point",
        BLOCK
        + OVER
        + [
            (
                "rotate",
                [30, 40, 50, "block.vtx[*]"],
                {"worldSpace": True, "pivot": (10, 20, 30)},
            )
        ],
        frozen("block"),
    ),
    (
        "rotate vertices by the world through a point",
        BLOCK
        + OVER
        + [
            (
                "rotate",
                [30, 40, 50, "block.vtx[*]"],
                {"worldSpace": True, "relative": True, "pivot": (10, 20, 30)},
            )
        ],
        frozen("block"),
    ),
    (
        "scale vertices in both spaces",
        BLOCK
        + OVER
        + [
            (
                "scale",
                [2, 3, 4, "block.vtx[*]"],
                {"worldSpace": True, "objectSpace": True},
            )
        ],
        frozen("block"),
    ),
]
CASES["queries"] += [
    (
        "duplicate a node a choice reads",
        [("duplicate", ["block"], {"name": "copied", "parentOnly": True})],
        [
            ("listConnections", ["copied"], {}),
            ("listConnections", ["picked.input"], {}),
        ],
    ),
]
CASES["curves"] += [
    (
        "key a plug of a pattern of three",
        TWO
        + [
            ("createNode", ["transform"], {"name": "pat3"}),
            ("setKeyframe", ["pat*.translateX"], {"time": 3, "value": 2}),
            ("setKeyframe", ["pat*"], {"time": 5, "attribute": "rotateX"}),
        ],
        [
            ("ls", [], {"dependencyNodes": True}),
            ("keyframe", ["pat*.translateX"], {"query": True, "name": True}),
            ("keyframe", ["pat*"], {"query": True, "name": True}),
        ],
    ),
    (
        "give the tangents of a driven key an angle",
        [
            ("createNode", ["transform"], {"name": "pat1"}),
            ("createNode", ["transform"], {"name": "pat2"}),
        ]
        + [
            (
                "setDrivenKeyframe",
                ["pat1.translateY"],
                {
                    "currentDriver": "pat2.translateX",
                    "driverValue": given,
                    "value": value,
                },
            )
            for given, value in ((0, 0), (2, 3), (5, 1))
        ]
        + [
            (
                "keyTangent",
                ["pat1_translateY"],
                {
                    "edit": True,
                    "index": (1, 1),
                    "lock": False,
                    "inAngle": 30,
                    "outAngle": -20,
                },
            )
        ],
        [
            ("keyTangent", ["pat1_translateY"], {"query": True, flag: True})
            for flag in ("inAngle", "outAngle", "inWeight", "ix", "iy", "ox", "oy")
        ],
    ),
    (
        "ask the weights of a driven key",
        [
            ("createNode", ["transform"], {"name": "pat1"}),
            ("createNode", ["transform"], {"name": "pat2"}),
        ]
        + [
            (
                "setDrivenKeyframe",
                ["pat1.translateY"],
                {
                    "currentDriver": "pat2.translateX",
                    "driverValue": given,
                    "value": value,
                },
            )
            for given, value in ((0, 0), (2, 3), (5, 1))
        ]
        + [
            (
                "keyTangent",
                ["pat1_translateY"],
                {"edit": True, "weightedTangents": True},
            )
        ],
        [
            ("keyTangent", ["pat1_translateY"], {"query": True, flag: True})
            for flag in ("inAngle", "outAngle", "inWeight", "outWeight")
        ],
    ),
]


def worded(*names):
    """Transforms made with names that are words of MEL."""
    return [("createNode", ["transform"], {"name": name}) for name in names]


SCALED = (
    BLOCK
    + ROPE
    + SPOT
    + [
        ("createNode", ["transform"], {"name": "over"}),
        ("parent", ["block", "rope", "spot", "over"], {"relative": True}),
        set_attr("over.rotate", 35, -20, 50),
        set_attr("over.scale", 1.2, 0.8, 1.5),
        set_attr("over.scalePivot", 10, 20, -10),
    ]
)
CASES["points"] += [
    (
        "scale a mesh in the world by factors that differ",
        BLOCK + [("scale", [2, 3, 4, "block"], {"worldSpace": True, "relative": True})],
        frozen("block"),
    ),
    (
        "scale a family in the world by factors that differ",
        SCALED + [("scale", [2, 3, 4, "over"], {"worldSpace": True})],
        frozen("block") + roped() + SPOTTED + iced("over"),
    ),
    (
        "scale a family in the world about a point",
        SCALED
        + [("scale", [2, 3, 4, "over"], {"worldSpace": True, "pivot": (10, 20, 30)})],
        frozen("block") + roped() + iced("over"),
    ),
    (
        "move vertices of a cube with history",
        [MADE_BLOCK, ("move", [10, 20, 30, "block.vtx[1:2]"], {"relative": True})],
        frozen("block") + [("listHistory", ["block"], {})],
    ),
    (
        "freeze the rotation of a mesh with a keyed scale",
        [
            BLOCK[0],
            set_attr("block.rotate", 10, 20, 30),
            ("setKeyframe", ["block.scaleX"], {"time": 1, "value": 2}),
            ("setKeyframe", ["block.scaleX"], {"time": 5, "value": 3}),
            ("getAttr", ["block.scaleX"], {}),
            ("makeIdentity", ["block"], {"apply": True, "rotate": True}),
        ],
        frozen("block") + drivers_into("block.scaleX"),
    ),
    (
        "freeze a mesh with a keyed scale",
        [
            BLOCK[0],
            ("setKeyframe", ["block.scaleX"], {"time": 1, "value": 2}),
            ("makeIdentity", ["block"], {"apply": True}),
        ],
        iced("block"),
    ),
    (
        "group a mesh with moved vertices",
        [
            ("move", [10, 0, 0, "tweaked.vtx[0]"], {"relative": True}),
            ("group", ["tweaked"], {"name": "held"}),
        ],
        [
            ("polyEvaluate", ["tweaked"], {"vertex": True}),
            ("xform", ["tweaked.vtx[*]"], {"query": True, "translation": True}),
            ("listRelatives", ["held"], {"children": True}),
        ],
    ),
    (
        "duplicate a member of a set by its message",
        [
            BLOCK[0],
            ("sets", [], {"name": "held", "empty": True}),
            connect("block.message", "held.dnSetMembers", nextAvailable=True),
            ("duplicate", ["block"], {"name": "copied"}),
        ],
        [
            ("sets", ["held"], {"query": True}),
            ("listConnections", ["copied"], {"plugs": True, "connections": True}),
        ],
    ),
]
CASES["rig"] += [
    (
        "scale constrain a joint that follows no scale",
        bone("top") + bone("low", "top") + [("scaleConstraint", ["leader", "low"], {})],
        drivers_into("low_scaleConstraint1.constraintScaleCompensate")
        + [("getAttr", ["low.scale"], {})],
    ),
    (
        "scale constrain a joint that follows another scale",
        [("createNode", ["transform"], {"name": "plain"})]
        + bone("low", "plain")
        + [
            connect("leader.scale", "low.inverseScale"),
            ("scaleConstraint", ["leader", "low"], {}),
        ],
        drivers_into("low_scaleConstraint1.constraintScaleCompensate")
        + [("getAttr", ["low.scale"], {})],
    ),
]
CASES["names"] += [
    (
        "name nodes with words of MEL",
        worded("do", "for", "print", "do1", "Do", "while", "yes")
        + [("createNode", ["condition"], {"name": "int"})],
        [("ls", [], {"type": ["transform", "condition"]})],
    ),
    (
        "rename a node to a word of MEL",
        worded("thing") + [("rename", ["thing", "string"], {})],
        [("objExists", ["string"], {}), ("objExists", ["string1"], {})],
    ),
]
CASES["curves"] += [
    (
        "key a compound twice",
        TWO
        + [
            set_attr("pat1.translate", 10, 20, 30),
            ("setKeyframe", ["pat1.translate"], {"time": 1}),
            (
                "setKeyframe",
                ["pat1"],
                {"attribute": "translate", "time": 5, "value": 7},
            ),
        ],
        [
            ("keyframe", ["pat1"], {"query": True, "name": True}),
            (
                "keyframe",
                ["pat1.translate"],
                {"query": True, "timeChange": True, "valueChange": True},
            ),
            ("findKeyframe", ["pat1"], {"attribute": "translate", "which": "last"}),
        ],
    ),
    (
        "cut the keys of a compound",
        TWO
        + [
            ("setKeyframe", ["pat1.translate"], {"time": 1, "value": 1}),
            ("setKeyframe", ["pat1.translate"], {"time": 5, "value": 2}),
            ("cutKey", ["pat1"], {"attribute": "translate", "time": (5, 5)}),
        ],
        [("keyframe", ["pat1.translate"], {"query": True, "timeChange": True})],
    ),
    (
        "insert a key on a plug with none",
        TWO + [("setKeyframe", ["pat1.translateX"], {"insert": True, "time": 3})],
        drivers_into("pat1.translateX"),
    ),
    (
        "scale keys to a half tick",
        TWO
        + [
            ("setKeyframe", ["pat1.rotateY"], {"time": time, "value": value})
            for time, value in (
                (0, 1.99),
                (3, -2.18),
                (4, -1.83),
                (7, -3.02),
                (8, 2.65),
            )
        ]
        + [("scaleKey", ["pat1.rotateY"], {"timePivot": 5.0, "timeScale": -0.5})],
        [("keyframe", ["pat1.rotateY"], {"query": True, "timeChange": True})],
    ),
]


def turned_points(*calls):
    """A mesh under a parent that turns and scales it, and calls on it."""
    return BLOCK + OVER + list(calls)


CASES["points"] += [
    (
        "rotate vertices and their node in the world",
        turned_points(
            ("rotate", [3, -15, -45, "block.vtx[0:1]", "block"], {"worldSpace": True})
        ),
        frozen("block"),
    ),
    (
        "rotate vertices and their node about a point",
        turned_points(
            (
                "rotate",
                [3, -15, -45, "block", "block.vtx[0:1]"],
                {"relative": True, "pivot": (10, 20, 30)},
            )
        ),
        frozen("block"),
    ),
    (
        "scale a mesh and its vertices in the world",
        BLOCK
        + [
            (
                "scale",
                [2, 3, 4, "block.vtx[0]", "block"],
                {"worldSpace": True, "relative": True},
            )
        ],
        frozen("block"),
    ),
]
CASES["rig"] += [
    (
        "make a joint with no place under a placed node",
        [
            ("createNode", ["transform"], {"name": "over"}),
            set_attr("over.translate", 3, -2, 1),
            set_attr("over.rotate", 35, -20, 50),
            set_attr("over.scale", 1.2, 0.8, 1.5),
            ("select", ["over"], {}),
            ("joint", [], {"name": "low"}),
            ("joint", [], {"name": "lower"}),
        ],
        frozen(None, "low", "lower"),
    ),
]


def constrained(kind, *more):
    """A transform a target constrains, then more calls."""
    return [
        ("createNode", ["transform"], {"name": "aims"}),
        ("createNode", ["transform"], {"name": "held"}),
        set_attr("aims.translate", 1, 2, 3),
        (kind, ["aims", "held"], {}),
    ] + list(more)


def joint_chain(*calls):
    """Three joints in a chain, each driving the inverse scale of the next,
    then calls on them."""
    return [
        ("createNode", ["joint"], {"name": "upper"}),
        ("createNode", ["joint"], {"name": "middle", "parent": "upper"}),
        ("createNode", ["joint"], {"name": "lower", "parent": "middle"}),
        set_attr("upper.scale", 2, 2, 2),
        ("connectAttr", ["upper.scale", "middle.inverseScale"], {}),
        ("connectAttr", ["middle.scale", "lower.inverseScale"], {}),
    ] + list(calls)


def inverse_scales(*names):
    """What drives the inverse scale of joints, and where they are."""
    asked = [("ls", [], {"type": "joint"})]
    for name in names:
        asked += [
            (
                "listConnections",
                [name + ".inverseScale"],
                {"source": True, "destination": False, "plugs": True},
            ),
            ("xform", [name], {"query": True, "worldSpace": True, "matrix": True}),
        ]
    return asked


LEFT = [("ls", [], {"type": ["transform", "constraint"]})]

CASES["points"] += [
    (
        "delete the target of a constraint under an empty transform",
        constrained("pointConstraint", ("delete", ["aims"], {})),
        LEFT,
    ),
    (
        "delete the target of a constraint of empty transforms in groups",
        constrained(
            "pointConstraint",
            ("group", ["held"], {"name": "low"}),
            ("group", ["low"], {"name": "high"}),
            ("createNode", ["transform"], {"name": "side", "parent": "high"}),
            ("delete", ["aims"], {}),
        ),
        LEFT,
    ),
    (
        "delete the target of a constraint of a constrained target",
        constrained(
            "pointConstraint",
            ("createNode", ["transform"], {"name": "last"}),
            ("pointConstraint", ["held", "last"], {}),
            ("delete", ["aims"], {}),
        ),
        LEFT,
    ),
    (
        "delete the target of a constraint of a parent",
        constrained(
            "orientConstraint",
            ("createNode", ["transform"], {"name": "kid", "parent": "held"}),
            ("delete", ["aims"], {}),
        ),
        LEFT,
    ),
    (
        "delete the target of a constraint of a joint",
        [
            ("createNode", ["transform"], {"name": "aims"}),
            ("createNode", ["joint"], {"name": "bone"}),
            ("pointConstraint", ["aims", "bone"], {}),
            ("delete", ["aims"], {}),
        ],
        LEFT,
    ),
    (
        "delete a constraint and its target",
        constrained(
            "pointConstraint", ("delete", ["held_pointConstraint1", "aims"], {})
        ),
        LEFT,
    ),
    (
        "delete the constraints of an empty transform",
        constrained("parentConstraint", ("delete", ["held"], {"constraints": True})),
        LEFT,
    ),
    (
        "delete the constraints of a transform with a locked value",
        constrained(
            "pointConstraint",
            ("orientConstraint", ["aims", "held"], {}),
            ("setAttr", ["held.translateX"], {"lock": True}),
            ("delete", ["held"], {"constraints": True}),
        ),
        LEFT,
    ),
    (
        "remove the last target of a constraint",
        constrained(
            "pointConstraint",
            ("pointConstraint", ["aims", "held"], {"edit": True, "remove": True}),
        ),
        LEFT + [("getAttr", ["held.translate"], {})],
    ),
    (
        "duplicate a joint chain",
        joint_chain(("duplicate", ["upper"], {"name": "copy", "renameChildren": True})),
        inverse_scales("copy", "middle1", "lower1"),
    ),
    (
        "duplicate a joint of a chain",
        joint_chain(
            ("duplicate", ["middle"], {"name": "copy", "renameChildren": True}),
            ("duplicate", ["lower"], {"name": "alone", "parentOnly": True}),
        ),
        inverse_scales("copy", "lower1", "alone"),
    ),
    (
        "duplicate joints another node scales",
        [
            ("createNode", ["joint"], {"name": "upper"}),
            ("createNode", ["transform"], {"name": "between", "parent": "upper"}),
            ("createNode", ["joint"], {"name": "lower", "parent": "between"}),
            ("connectAttr", ["between.scale", "lower.inverseScale"], {}),
            ("duplicate", ["upper"], {"name": "copy", "renameChildren": True}),
        ],
        inverse_scales("copy", "lower1"),
    ),
    (
        "freeze a joint with skin",
        [("makeIdentity", ["skinTip"], {"apply": True, "rotate": True})],
        frozen(None, "skinTip"),
    ),
    (
        "reset a group above a joint with skin",
        [
            ("group", ["skinRoot"], {"name": "holds"}),
            set_attr("holds.translate", 1, 2, 3),
            ("makeIdentity", ["holds"], {}),
        ],
        frozen(None, "holds"),
    ),
    (
        "freeze a translation driven whole, at rest",
        BLOCK
        + [
            ("createNode", ["transform"], {"name": "gives"}),
            ("connectAttr", ["gives.translate", "block.translate"], {}),
            ("makeIdentity", ["block"], {"apply": True}),
        ],
        frozen("block"),
    ),
    (
        "freeze a rotation driven whole",
        BLOCK
        + [
            ("createNode", ["transform"], {"name": "gives"}),
            set_attr("gives.rotate", 0, 0, 30),
            ("connectAttr", ["gives.rotate", "block.rotate"], {}),
            ("makeIdentity", ["block"], {"apply": True}),
        ],
        frozen("block"),
    ),
    (
        "rotate a node about a point, absolute",
        BLOCK + OVER + [("rotate", [3, -15, -45, "block"], {"pivot": (1, 2, 3)})],
        frozen("block"),
    ),
    (
        "rotate a node then its vertices about a point, absolute",
        BLOCK
        + OVER
        + [
            (
                "rotate",
                [3, -15, -45, "block.vtx[0]", "block", "block.vtx[0]"],
                {"pivot": (1, 2, 3)},
            )
        ],
        frozen("block"),
    ),
    (
        "rotate vertices before and after their node",
        BLOCK
        + OVER
        + [("rotate", [3, -15, -45, "block.vtx[0]", "block", "block.vtx[1]"], {})],
        frozen("block"),
    ),
    (
        "scale a node and its parent in the world",
        BLOCK
        + OVER
        + [
            ("scale", [2, 3, 4, "block", "over", "block.vtx[0]"], {"worldSpace": True}),
        ],
        frozen("block"),
    ),
    (
        "cluster a new cube",
        [
            (
                "polyCube",
                [],
                {"name": "solid", "constructionHistory": False},
            ),
            ("cluster", ["solid"], {"name": "holds"}),
        ],
        [("ls", [], {}), ("listHistory", ["solid"], {})],
    ),
]
CASES["queries"] += [
    (
        "deform a mesh with components in sets",
        [("deltaMush", ["blockShape"], {})],
        [("listHistory", ["blockShape"], {})],
    ),
]
CASES["layers"] += [
    (
        "relatives of an animation layer",
        [("sets", ["box"], {"addElement": "layerB"})],
        [
            ("listRelatives", ["layerB"], {"children": True, "fullPath": True}),
            ("listRelatives", ["layerB"], {"shapes": True}),
            ("listRelatives", ["layerB"], {"parent": True}),
            ("listRelatives", ["BaseAnimation"], {}),
        ],
    ),
]
CASES["curves"] += [
    (
        "step the tangent into a key",
        [
            ("keyTangent", ["auto"], {"inTangentType": "step", "time": (3, 8)}),
            (
                "keyTangent",
                ["auto"],
                {"inTangentType": "step", "outTangentType": "flat", "time": (3, 8)},
            ),
        ],
        [
            ("keyTangent", ["auto"], {"query": True, "inTangentType": True}),
            ("keyTangent", ["auto"], {"query": True, "outTangentType": True}),
        ],
    ),
]


def locking(*names):
    """A transform under another one, with the plugs named locked."""
    calls = [
        ("createNode", ["transform"], {"name": "over"}),
        ("createNode", ["transform"], {"name": "held", "parent": "over"}),
        ("createNode", ["transform"], {"name": "gives"}),
    ]
    for name in names:
        calls.append(("setAttr", [name], {"lock": True}))
    return calls


def held_plugs(*names):
    asked = []
    for name in names:
        asked += [
            ("getAttr", [name], {}),
            ("getAttr", [name], {"settable": True}),
            ("getAttr", [name], {"lock": True}),
        ]
    return asked


LEFT_IN_RIG = [
    ("ls", [], {}),
    ("getAttr", ["hip.translate"], {}),
]
CASES["points"] += [
    (
        "set a compound with a locked child",
        locking("held.translateX")
        + [
            set_attr("held.translate", 1, 2, 3),
            set_attr("|over|held.t", 1, 2, 3),
            set_attr("held.t.tx", 1),
            set_attr("held.translateY", 5),
        ],
        held_plugs("held.translate", "held.translateX", "held.translateY"),
    ),
    (
        "set a compound with a driven child",
        locking()
        + [
            ("connectAttr", ["gives.translateX", "held.translateX"], {}),
            ("setKeyframe", ["held"], {"attribute": "translateY", "time": 1}),
            set_attr("held.t", 1, 2, 3),
            set_attr("held.tx", 1),
        ],
        held_plugs("held.translate", "held.translateX"),
    ),
    (
        "set elements of a locked multi",
        [
            ("createNode", ["ramp"], {"name": "shades"}),
            (
                "setAttr",
                ["shades.colorEntryList[0].color", 0.25, 0.5, 0.75],
                {"type": "double3"},
            ),
            set_attr("shades.colorEntryList[0].position", 0.5),
            ("setAttr", ["shades.colorEntryList"], {"lock": True}),
            set_attr("shades.cel[0].ecg", 1),
            set_attr("shades.colorEntryList[0].color", 1, 1, 1),
            set_attr("shades.colorEntryList[0].position", 0.25),
        ],
        held_plugs(
            "shades.colorEntryList[0].color",
            "shades.colorEntryList[0].colorG",
            "shades.colorEntryList[0].position",
        ),
    ),
    (
        "set a colour of a ramp with a locked channel",
        [
            ("createNode", ["ramp"], {"name": "shades"}),
            (
                "setAttr",
                ["shades.colorEntryList[0].color", 0.25, 0.5, 0.75],
                {"type": "double3"},
            ),
            ("setAttr", ["shades.colorEntryList[0].colorG"], {"lock": True}),
            set_attr("shades.cel[0].ec", 1, 1, 1),
            set_attr("shades.cel[0].ecg", 1),
            set_attr("shades.cel[0].ecr", 1),
        ],
        held_plugs("shades.colorEntryList[0].color", "shades.colorEntryList[0].colorR"),
    ),
    (
        "instance a joint with no child",
        [
            ("createNode", ["joint"], {"name": "sole"}),
            ("instance", ["sole"], {}),
        ],
        [("ls", [], {"type": "transform"})],
    ),
    (
        "add a proxy of a plug with a default",
        locking()
        + [
            ("addAttr", ["gives"], {"longName": "size", "proxy": "held.scaleY"}),
        ],
        [
            ("addAttr", ["gives.size"], {"query": True, "defaultValue": True}),
            ("attributeQuery", ["size"], {"node": "gives", "listDefault": True}),
            ("getAttr", ["gives.size"], {}),
        ],
    ),
]
CASES["rig"] += [
    ("delete a skinned mesh", [("delete", ["body"], {})], LEFT_IN_RIG),
    ("delete joints of a skin", [("delete", ["knee"], {})], LEFT_IN_RIG),
    (
        "delete a skinned mesh and its joints",
        [("delete", ["body", "hip"], {})],
        [("ls", [], {})],
    ),
    ("delete every joint of a skin", [("delete", ["hip"], {})], [("ls", [], {})]),
    (
        "set a driven key with tangents Maya lacks",
        [
            (
                "setDrivenKeyframe",
                ["hip.scaleZ"],
                {
                    "currentDriver": "follower.translateZ",
                    "driverValue": 1,
                    "value": 2,
                    side: kind,
                },
            )
            for side in ("inTangentType", "outTangentType")
            for kind in ("fixed", "round")
        ],
        [("ls", [], {"type": "animCurve"}), ("getAttr", ["hip.scaleZ"], {})],
    ),
]
CASES["curves"] += [
    (
        "ask for tangents Maya lacks",
        [
            (
                "setKeyframe",
                ["auto"],
                {"time": 3, "value": 2, "inTangentType": "round"},
            ),
            (
                "setKeyframe",
                ["auto"],
                {
                    "time": 3,
                    "value": 2,
                    "inTangentType": "fixed",
                    "outTangentType": "round",
                },
            ),
            ("keyTangent", ["auto"], {"outTangentType": "round"}),
        ],
        [("keyframe", ["auto"], {"query": True, "timeChange": True})],
    ),
]


def family(space, *calls):
    """A transform with a shape and nodes under it, in a namespace."""
    if space:
        made = [("namespace", [], {"addNamespace": space})]
        space += ":"
    else:
        made = []
    for node_type, name, above in (
        ("transform", "ball1", None),
        ("locator", "ballShape1", "ball1"),
        ("transform", "kid", "ball1"),
        ("locator", "kidShape", "kid"),
        ("transform", "arm3", "kid"),
        ("locator", "loose", "arm3"),
    ):
        flags = {"name": space + name}
        if above is not None:
            flags["parent"] = space + above
        made.append(("createNode", [node_type], flags))
    return made + list(calls)


SHOWN_AFTER = [("ls", [], {"dagObjects": True, "long": True})]
CASES["points"] += [
    (
        "duplicate a tree renaming its children",
        family("", ("duplicate", ["ball1"], {"renameChildren": True})),
        SHOWN_AFTER,
    ),
    (
        "duplicate a tree under a name renaming its children",
        family(
            "",
            ("duplicate", ["ball1"], {"renameChildren": True, "name": "copy2"}),
        ),
        SHOWN_AFTER,
    ),
    (
        "duplicate a tree of a namespace",
        family("fam", ("duplicate", ["fam:ball1"], {})),
        SHOWN_AFTER,
    ),
    (
        "duplicate a tree of a namespace renaming its children",
        family(
            "fam",
            ("duplicate", ["fam:ball1"], {"renameChildren": True}),
            ("duplicate", ["fam:ball1"], {"renameChildren": True, "name": "copy"}),
        ),
        SHOWN_AFTER,
    ),
    (
        "hide what is above the selection",
        family(
            "",
            ("createNode", ["transform"], {"name": "away"}),
            ("select", ["arm3", "away", "kidShape", "kid.translateX", "ball1"], {}),
            ("hide", ["kid"], {}),
        ),
        [("ls", [], {"selection": True})],
    ),
    (
        "hide the selection",
        family("", ("select", ["arm3", "kid"], {}), ("hide", [], {})),
        [("ls", [], {"selection": True}), ("getAttr", ["arm3.visibility"], {})],
    ),
    (
        "limit a locked value",
        [
            ("createNode", ["transform"], {"name": "held"}),
            set_attr("held.translate", 4, 5, 6),
            ("setAttr", ["held.translateZ"], {"lock": True}),
            (
                "transformLimits",
                ["held"],
                {"translationZ": [-1.9, -0.7], "enableTranslationZ": [False, True]},
            ),
        ],
        [
            ("getAttr", ["held.translate"], {}),
            ("getAttr", ["held.translateZ"], {"lock": True}),
        ],
    ),
]
CASES["layers"] += [
    (
        "delete the base layer",
        [("delete", ["BaseAnimation"], {})],
        [("ls", [], {})],
    ),
    (
        "connections of plugs with an alias",
        [
            ("aliasAttr", ["other", "box_translateZ_layerB.weightB"], {}),
            ("aliasAttr", ["nick", "box.translateZ"], {}),
        ],
        [
            (
                "listConnections",
                ["box_translateZ_layerB"],
                {"connections": True, "plugs": True},
            ),
            ("listConnections", ["layerB"], {"connections": True, "plugs": True}),
            ("listConnections", ["box"], {"connections": True, "plugs": True}),
            (
                "connectionInfo",
                ["layerB.foregroundWeight"],
                {"destinationFromSource": True},
            ),
            (
                "connectionInfo",
                ["layerB.dagSetMembers[0]"],
                {"sourceFromDestination": True},
            ),
        ],
    ),
]


SET_LIMITS = [
    ("createNode", ["transform"], {"name": "held"}),
    set_attr("held.rotate", 40, 50, 60),
    set_attr("held.maxRotXLimit", 10),
    set_attr("held.maxRotXLimitEnable", True),
    set_attr("held.minRotLimitEnable", True, True, True),
    set_attr("held.minRotLimit", 0, 70, 20),
]
CASES["points"] += [
    ("limit values with setAttr", SET_LIMITS, [("getAttr", ["held.rotate"], {})]),
]


def transforms(*names):
    return [("createNode", ["transform"], {"name": name}) for name in names]


def keys_of(attribute, *keys):
    """Keys of a plug, each a time and a value."""
    made = []
    for time, value in keys:
        made.append(("setKeyframe", [attribute], {"time": time, "value": value}))
    return made


def drive(attribute, driver, *keys):
    """Driven keys of a plug, each a driver value and a value."""
    made = []
    for at, value in keys:
        flags = {"currentDriver": driver, "driverValue": at, "value": value}
        made.append(("setDrivenKeyframe", [attribute], flags))
    return made


def linked(*plugs):
    """What is connected to each plug."""
    flags = {"connections": True, "plugs": True}
    return [("listConnections", [plug_name], flags) for plug_name in plugs]


def values(*plugs):
    return [("getAttr", [plug_name], {}) for plug_name in plugs]


TWO_KEYS = ((1, 1), (5, 5))
KEYED_BALL = transforms("ball") + keys_of("ball.translateX", *TWO_KEYS)
TARGETS = transforms("ball", "tip", "end") + [
    set_attr("ball.translate", 1, 2, 3),
    set_attr("ball.rotate", 10, 20, 30),
    set_attr("tip.translate", 4, 6, 8),
    set_attr("tip.rotate", 40, 5, 15),
    set_attr("end.translate", -2, 3, 9),
    set_attr("end.rotate", -10, 25, 60),
]
OFFSET_ASKED = {"query": True, "offset": True}
PLACED_BALL = [
    ("getAttr", ["ball.translate"], {}),
    ("getAttr", ["ball.rotate"], {}),
    ("xform", ["ball"], {"query": True, "worldSpace": True, "matrix": True}),
]
CASES["points"] += [
    (
        "hold a value over keys",
        KEYED_BALL + [set_attr("ball.translate", 7, 8, 9)],
        PLACED_BALL + values("ball.translateX", "ball_translateX.output"),
    ),
    (
        "hold what move and xform give over keys",
        KEYED_BALL
        + keys_of("ball.rotateY", (1, 10), (5, 50))
        + [
            ("move", [3, 4, 5, "ball"], {"relative": True}),
            ("xform", ["ball"], {"rotation": [11, 22, 33]}),
        ],
        PLACED_BALL,
    ),
    (
        "hold a value over a constraint",
        TARGETS
        + [
            ("pointConstraint", ["tip", "ball"], {}),
            set_attr("ball.translateY", 50),
        ],
        PLACED_BALL + values("ball.translateY"),
    ),
    (
        "hold a value until the time changes",
        KEYED_BALL + [set_attr("ball.translateX", 7), ("currentTime", [3], {})],
        PLACED_BALL,
    ),
    (
        "key a held value",
        KEYED_BALL
        + [
            set_attr("ball.translateX", 8),
            ("setKeyframe", ["ball.translateX"], {"time": 3}),
        ],
        [("keyframe", ["ball"], {"query": True, "valueChange": True})],
    ),
    (
        "key a constrained translate",
        TARGETS
        + [
            ("pointConstraint", ["tip", "end", "ball"], {}),
            ("setKeyframe", ["ball.translateX"], {"time": 1, "value": 5}),
        ],
        PLACED_BALL
        + [
            ("ls", [], {"type": ["pairBlend", "animCurve"]}),
            (
                "listAttr",
                ["ball"],
                {"userDefined": True},
            ),
        ]
        + linked("ball.translateX", "ball.translateY", "pairBlend1.weight")
        + values(
            "pairBlend1.inTranslate1", "pairBlend1.inTranslate2", "ball.blendPoint1"
        ),
    ),
    (
        "key a constrained rotate on every channel",
        TARGETS
        + [
            ("orientConstraint", ["tip", "ball"], {}),
            ("setKeyframe", ["ball"], {"attribute": "rotate", "time": 1}),
            set_attr("ball.blendOrient1", 0.25),
        ],
        PLACED_BALL
        + [("ls", [], {"type": ["pairBlend", "animCurve"]})]
        + linked("ball.rotateX", "ball_rotateX.output", "pairBlend1.inRotateY2"),
    ),
    (
        "key a parent constrained node",
        TARGETS
        + [
            ("parentConstraint", ["tip", "ball"], {"maintainOffset": True}),
            ("setKeyframe", ["ball.translateY"], {"time": 1, "value": 3}),
            ("setKeyframe", ["ball.rotateZ"], {"time": 1, "value": 30}),
        ],
        PLACED_BALL + [("ls", [], {"type": ["pairBlend", "animCurve"]})],
    ),
    (
        "constrain keyed channels",
        TARGETS
        + keys_of("ball.translateX", *TWO_KEYS)
        + keys_of("ball.rotateY", (1, 10), (5, 50))
        + [
            ("pointConstraint", ["tip", "ball"], {}),
            ("orientConstraint", ["tip", "ball"], {}),
        ],
        PLACED_BALL
        + [("ls", [], {"type": ["pairBlend", "animCurve", "constraint"]})]
        + linked("ball.translateX", "ball.rotateY", "ball_translateX.output"),
    ),
    (
        "parent constrain keyed channels",
        TARGETS
        + keys_of("ball.translateX", *TWO_KEYS)
        + [("parentConstraint", ["tip", "end", "ball"], {})],
        PLACED_BALL + [("ls", [], {"type": ["pairBlend", "constraint"]})],
    ),
    (
        "constrain channels a constraint drives",
        TARGETS
        + [
            ("parentConstraint", ["tip", "ball"], {}),
            ("pointConstraint", ["end", "ball"], {}),
            ("orientConstraint", ["end", "ball"], {}),
        ],
        PLACED_BALL,
    ),
    (
        "give a constraint its target again",
        TARGETS
        + [
            ("pointConstraint", ["tip", "ball"], {"maintainOffset": True}),
            set_attr("tip.translateX", 5),
            ("pointConstraint", ["tip", "ball"], {}),
            ("pointConstraint", ["tip", "ball"], {"offset": [1, 1, 1]}),
        ],
        PLACED_BALL
        + values("ball_pointConstraint1.offset")
        + [("pointConstraint", ["ball_pointConstraint1"], OFFSET_ASKED)],
    ),
    (
        "constrain with offsets",
        TARGETS
        + [
            ("pointConstraint", ["tip", "ball"], {"offset": [1, 2, 3]}),
            ("orientConstraint", ["tip", "ball"], {"offset": [10, 20, 30]}),
            (
                "orientConstraint",
                ["ball_orientConstraint1"],
                {"edit": True, "offset": [5, 6, 7]},
            ),
        ],
        PLACED_BALL
        + values("ball_pointConstraint1.offset", "ball_orientConstraint1.offset")
        + [("orientConstraint", ["ball"], OFFSET_ASKED)],
    ),
    (
        "drive a plug by two drivers",
        transforms("ball", "knob", "dial")
        + drive("ball.translateX", "knob.translateY", (0, 1), (10, 5))
        + drive("ball.translateX", "dial.translateY", (0, 20), (10, 40))
        + [set_attr("knob.translateY", 5), set_attr("dial.translateY", 5)],
        [
            ("ls", [], {"type": ["blendWeighted", "animCurve"]}),
            (
                "setDrivenKeyframe",
                ["ball.translateX"],
                {"query": True, "currentDriver": True},
            ),
            (
                "setDrivenKeyframe",
                ["ball.translateX"],
                {"query": True, "driver": True},
            ),
        ]
        + values("ball.translateX", "blendWeighted1.current")
        + linked("ball.translateX", "blendWeighted1.input"),
    ),
    (
        "drive a plug keyed over time",
        transforms("ball", "knob")
        + keys_of("ball.translateX", *TWO_KEYS)
        + drive("ball.translateX", "knob.translateY", (0, 1), (10, 5)),
        [("ls", [], {"type": ["blendWeighted", "animCurve"]})]
        + values("ball.translateX")
        + linked("ball.translateX", "blendWeighted1.input"),
    ),
    (
        "key a driven plug by a driver value",
        transforms("ball", "knob")
        + drive("ball.translateX", "knob.translateY", (0, 1), (10, 5))
        + [("setKeyframe", ["ball.translateX"], {"float": 7, "value": 9})],
        [
            ("ls", [], {"type": "animCurve"}),
            (
                "keyframe",
                ["ball_translateX"],
                {"query": True, "valueChange": True, "floatChange": True},
            ),
        ],
    ),
    (
        "delete the curve of a held and a locked plug",
        KEYED_BALL
        + keys_of("ball.translateY", (1, 7), (5, 5))
        + [
            ("setAttr", ["ball.translateY"], {"lock": True}),
            ("delete", ["ball_translateX", "ball_translateY"], {}),
        ],
        PLACED_BALL,
    ),
    (
        "edit the keys of a locked plug",
        KEYED_BALL
        + [
            ("setAttr", ["ball.translateX"], {"lock": True}),
            ("keyTangent", ["ball.translateX"], {"inTangentType": "linear"}),
            ("scaleKey", ["ball.translateX"], {"valueScale": 2}),
            ("setInfinity", ["ball.translateX"], {"preInfinite": "cycle"}),
            ("setKeyframe", ["ball.translateX"], {"time": 8, "value": 3}),
            ("cutKey", ["ball.translateX"], {"clear": True}),
        ],
        [
            (
                "keyframe",
                ["ball_translateX"],
                {"query": True, "valueChange": True},
            ),
            (
                "keyTangent",
                ["ball_translateX"],
                {"query": True, "inTangentType": True},
            ),
            ("getAttr", ["ball_translateX.preInfinity"], {}),
        ],
    ),
    (
        "delete attributes that drive",
        transforms("ball", "knob")
        + [
            (
                "addAttr",
                ["knob"],
                {"longName": "turn", "defaultValue": 3, "keyable": True},
            ),
            ("addAttr", ["knob"], {"longName": "lift", "defaultValue": 2}),
        ]
        + drive("ball.translateX", "knob.turn", (0, 2), (10, 8))
        + [
            ("connectAttr", ["knob.lift", "ball.scaleY"], {}),
            ("deleteAttr", ["knob.turn"], {}),
            ("deleteAttr", ["knob.lift"], {}),
        ],
        [("ls", [], {"type": "animCurve"})] + PLACED_BALL + values("ball.scale"),
    ),
    (
        "delete a keyed attribute",
        transforms("ball")
        + [("addAttr", ["ball"], {"longName": "glow", "keyable": True})]
        + keys_of("ball.glow", *TWO_KEYS)
        + [("deleteAttr", ["ball.glow"], {})],
        [("ls", [], {"type": "animCurve"})],
    ),
]


SHAPES_AFTER = [("ls", [], {"dagObjects": True, "long": True, "type": "transform"})]
SHAPES_AFTER += [("ls", [], {"type": "mesh", "long": True})]
CASES["points"] += [
    (
        "number names after the highest one",
        transforms("twig", "twig", "twig", "twig5", "twig5", "twig")
        + [("delete", ["twig1", "twig2"], {})]
        + transforms("twig", "leaf07", "leaf07", "leaf7", "leaf7", "leaf"),
        [("ls", ["twig*", "leaf*"], {})],
    ),
    (
        "number names of a namespace",
        [("namespace", [], {"addNamespace": "den"})]
        + transforms("den:cub4", "cub4", "cub4", "den:cub4", "cub", "den:cub", "cub"),
        [("ls", ["cub*", "den:*"], {})],
    ),
    (
        "number names with a hash",
        transforms("peg1", "peg3", "peg#", "peg#", "nut#", "nut#", "bolt_#_a")
        + [
            ("rename", ["peg1", "peg#"], {}),
            ("group", [], {"empty": True, "name": "peg#"}),
            ("spaceLocator", [], {"name": "peg#"}),
            ("duplicate", ["peg3"], {"name": "peg#"}),
        ],
        [("ls", ["peg*", "nut*", "bolt*"], {})],
    ),
    (
        "number renamed nodes",
        transforms("oak", "elm", "ash")
        + [
            ("rename", ["oak", "elm"], {}),
            ("rename", ["ash", "elm7"], {}),
            ("rename", ["elm7", "elm"], {}),
            ("rename", ["elm", "elm"], {}),
        ],
        [("ls", ["oak*", "elm*", "ash*"], {})],
    ),
    (
        "number duplicates",
        transforms("oak", "elm")
        + [("duplicate", ["oak"], {}), ("duplicate", ["oak"], {})]
        + [
            ("delete", ["oak1"], {}),
            ("duplicate", ["oak"], {}),
            ("duplicate", ["oak"], {"name": "elm"}),
            ("duplicate", ["oak2"], {}),
        ],
        [("ls", ["oak*", "elm*"], {})],
    ),
    (
        "name shapes and their transforms",
        [
            ("createNode", ["mesh"], {"name": name})
            for name in (
                "barShape5",
                "barShape5",
                "barShape",
                "barShape",
                "bar",
                "Shape",
                "Shape3",
                "fooshape",
                "fooShapeX",
                "foo5Shape7",
                "fooShape_1",
            )
        ],
        SHAPES_AFTER,
    ),
    (
        "name shapes of a namespace",
        [("namespace", [], {"addNamespace": "den"})]
        + [
            ("createNode", ["mesh"], {"name": name})
            for name in ("den:fooShape", "den:fooShape", "den:fooShape5", "den:foo")
        ],
        SHAPES_AFTER,
    ),
]


def cubes(*names):
    return [
        ("polyCube", [], {"name": name, "constructionHistory": False}) for name in names
    ]


def shading_group(name):
    flags = {"renderable": True, "noSurfaceShader": True, "empty": True, "name": name}
    return ("sets", [], flags)


GREY = "initialShadingGroup"


def held_by_sets(*names):
    asked = []
    for name in names:
        asked.append(("sets", [name], {"query": True}))
        asked.append(("sets", [name], {"query": True, "size": True}))
    return asked


PAINTED = cubes("ball", "box") + [
    shading_group("redSG"),
    shading_group("blueSG"),
    ("sets", ["ball.f[0:2]", "box"], {"forceElement": "redSG"}),
]
GROUPS = [
    ("ls", [], {"type": "groupId"}),
    ("getAttr", ["ballShape.instObjGroups[0].objectGroups"], {"multiIndices": True}),
]
CASES["points"] += [
    ("shade faces", PAINTED, held_by_sets("redSG", "blueSG", GREY) + GROUPS),
    (
        "shade faces again",
        PAINTED
        + [
            ("sets", ["ball.f[1:3]"], {"forceElement": "blueSG"}),
            ("sets", ["box.f[4]", "ball.f[5]"], {"edit": True, "forceElement": GREY}),
        ],
        held_by_sets("redSG", "blueSG", GREY) + GROUPS,
    ),
    (
        "shade a whole shape after its faces",
        PAINTED
        + [
            ("sets", ["ball"], {"forceElement": "blueSG"}),
            ("sets", ["box"], {"forceElement": GREY}),
        ],
        held_by_sets("redSG", "blueSG", GREY) + GROUPS[:1],
    ),
    (
        "add faces another shading group has",
        PAINTED
        + [
            ("sets", ["ball.f[2:4]"], {"addElement": "blueSG"}),
            ("sets", ["ball.f[2]", "box"], {"addElement": "redSG"}),
        ],
        held_by_sets("redSG", "blueSG", GREY),
    ),
    (
        "take faces out of a shading group",
        PAINTED
        + [
            ("sets", ["ball.f[0]"], {"remove": "redSG"}),
            ("sets", ["box"], {"remove": "redSG"}),
        ],
        held_by_sets("redSG") + GROUPS,
    ),
    (
        "shade the selected faces",
        PAINTED
        + [
            ("select", ["ball.f[4]", "box.f[1]"], {}),
            ("sets", [], {"edit": True, "forceElement": "blueSG"}),
        ],
        held_by_sets("redSG", "blueSG"),
    ),
    (
        "shade other components",
        PAINTED
        + [
            ("sets", ["ball.vtx[1]"], {"forceElement": "blueSG"}),
            ("sets", ["ball.e[1]"], {"addElement": "blueSG"}),
        ],
        held_by_sets("blueSG"),
    ),
    (
        "components in sets",
        cubes("ball", "box")
        + [
            ("sets", ["ball.f[0:2]", "ball.vtx[3]", "box.e[1:4]"], {"name": "bits"}),
            ("sets", ["ball.f[4]", "ball.map[2]"], {"addElement": "bits"}),
            ("sets", ["ball.f[1]", "box.e[3]"], {"remove": "bits"}),
            ("sets", ["ball", "box.vtx[*]"], {"name": "more"}),
            ("sets", ["ball.f[4]"], {"forceElement": "more"}),
        ],
        held_by_sets("bits", "more", GREY) + GROUPS,
    ),
    (
        "sets that hold components",
        cubes("ball")
        + [
            ("sets", ["ball.f[0:2]", "ball.vtx[3]"], {"name": "bits"}),
            ("sets", ["ball"], {"name": "whole"}),
        ],
        [
            ("listSets", [], {"object": "ball.f[0]"}),
            ("listSets", [], {"object": "ball.f[5]"}),
            ("listSets", [], {"object": "ball.vtx[3]"}),
            ("listSets", [], {"object": "ballShape"}),
            ("listSets", [], {"object": "ball.translateX"}),
            ("sets", ["ball.f[1]"], {"isMember": "bits"}),
            ("sets", ["ball.f[1:3]"], {"isMember": "bits"}),
            ("sets", ["ball"], {"isMember": "bits"}),
            ("sets", ["ball"], {"isMember": "whole"}),
            ("sets", ["ball"], {"isMember": GREY}),
        ],
    ),
    (
        "clear a set of components",
        cubes("ball")
        + [
            ("sets", ["ball.f[0:2]", "ball.vtx[3]"], {"name": "bits"}),
            ("sets", [], {"clear": "bits"}),
        ],
        held_by_sets("bits") + GROUPS[:1],
    ),
    (
        "delete a shading group of faces",
        PAINTED + [("delete", ["redSG"], {})],
        held_by_sets(GREY) + [("ls", [], {"type": "groupId"})],
    ),
    (
        "duplicate a shape with shaded faces",
        PAINTED + [("duplicate", ["ball"], {}), ("duplicate", ["ball1"], {})],
        held_by_sets("redSG", GREY) + [("ls", [], {"type": "groupId"})],
    ),
    (
        "sets with no name",
        transforms("ball")
        + [
            ("sets", ["ball"], {}),
            ("sets", [], {"empty": True}),
            ("sets", ["ball"], {}),
            ("sets", ["set1", "set2"], {"name": "all"}),
            ("sets", ["all"], {"addElement": "set1"}),
            ("sets", ["all"], {"addElement": "all"}),
            ("sets", ["ball"], {"addElement": "ball"}),
        ],
        held_by_sets("set1", "set2", "set3", "all"),
    ),
    (
        "connect to the next element",
        transforms("ball", "box", "peg", "nut", "ivy")
        + [
            ("sets", [], {"empty": True, "name": "bits"}),
            ("sets", ["ball"], {"addElement": "bits"}),
            ("sets", ["box"], {"addElement": "bits"}),
            ("sets", ["peg"], {"addElement": "bits"}),
            ("sets", ["ball"], {"remove": "bits"}),
            ("sets", ["nut"], {"addElement": "bits"}),
            ("sets", ["nut"], {"remove": "bits"}),
            (
                "connectAttr",
                ["ivy.instObjGroups[0]", "bits.dagSetMembers"],
                {"nextAvailable": True},
            ),
        ],
        linked(
            "ball.instObjGroups",
            "box.instObjGroups",
            "peg.instObjGroups",
            "ivy.instObjGroups",
        ),
    ),
]


def placed(name, translate, rotate, scale):
    return [
        set_attr(name + ".translate", *translate),
        set_attr(name + ".rotate", *rotate),
        set_attr(name + ".scale", *scale),
    ]


def values_of(name, *attributes):
    return values(*["{}.{}".format(name, attribute) for attribute in attributes])


def asked_in_world(name):
    """What `xform` gives of a node in the world."""
    asked = []
    for flag in ("translation", "rotation", "scale", "shear", "matrix"):
        asked.append(("xform", [name], {"query": True, "worldSpace": True, flag: True}))
    return asked


PLACES = ("translate", "rotate", "scale")
# Two chains, one under a parent that mirrors
WALLS = (
    transforms("wall", "tip")
    + [("createNode", ["transform"], {"name": "ball", "parent": "wall"})]
    + placed("wall", (1, 2, 3), (20, 35, 50), (-1.5, 2, 0.8))
    + placed("ball", (3, -1, 2), (100, -40, 15), (1.2, 0.7, 1.6))
    + placed("tip", (-2, 4, 1), (-30, 60, 170), (0.9, 1.1, 1.3))
)
PIVOTED = [
    set_attr("tip.rotatePivot", 1, 2, 3),
    set_attr("tip.scalePivot", 2, 1, 0),
    set_attr("tip.rotatePivotTranslate", 0.5, 0, 1),
    set_attr("tip.scalePivotTranslate", 0, 1, 0.5),
]
JOINT_CHAINS = [
    ("createNode", ["joint"], {"name": "hip"}),
    ("createNode", ["joint"], {"name": "knee", "parent": "hip"}),
    ("createNode", ["joint"], {"name": "neck"}),
    ("createNode", ["joint"], {"name": "head", "parent": "neck"}),
    ("connectAttr", ["hip.scale", "knee.inverseScale"], {}),
    ("connectAttr", ["neck.scale", "head.inverseScale"], {}),
    set_attr("knee.jointOrient", 15, 30, -20),
    set_attr("head.jointOrient", -40, 10, 25),
    set_attr("head.rotateOrder", 3),
]
JOINT_CHAINS += placed("hip", (1, 0, 2), (10, 20, 30), (1.5, 0.8, 1.2))
JOINT_CHAINS += placed("knee", (4, 1, 0), (5, 50, -15), (1.1, 1.4, 0.7))
JOINT_CHAINS += placed("neck", (-3, 2, 1), (60, -10, 45), (0.9, 1.3, 1.7))
JOINT_CHAINS += placed("head", (0, 5, 1), (-25, 35, 80), (1.2, 0.6, 1.1))
TURNED = [
    0.36, 0.48, -0.8, 0, -0.8, 0.6, 0, 0, 0.48, 0.64, 0.6, 0, 2, 3, 4, 1,
]  # fmt: skip
WORLD = {"worldSpace": True}
RELATIVE_WORLD = {"worldSpace": True, "relative": True}
THREE = transforms("k1", "k2", "k3") + [
    set_attr("k1.translate", 1, 2, 3),
    set_attr("k2.translate", 4, 5, 6),
    set_attr("k3.translate", 7, 8, 9),
]
HISTORY = (
    transforms("ball", "tip", "end")
    + keys_of("ball.translateX", *TWO_KEYS)
    + keys_of("ball.rotateY", *TWO_KEYS)
    + [
        ("pointConstraint", ["ball", "tip"], {}),
        ("connectAttr", ["ball.translateY", "end.translateY"], {}),
        ("createNode", ["multiplyDivide"], {"name": "times"}),
        ("connectAttr", ["ball.rotateY", "times.input1X"], {}),
        ("connectAttr", ["ball.translateZ", "times.input1Y"], {}),
        ("connectAttr", ["times.outputX", "end.rotateX"], {}),
        ("connectAttr", ["times.outputY", "end.scaleY"], {}),
    ]
)


def histories(*names):
    asked = []
    for name in names:
        for flag in ("", "future", "pruneDagObjects", "breadthFirst", "levels"):
            asked.append(("listHistory", [name], {flag: 1} if flag else {}))
    return asked


CASES["points"] += [
    ("read a node under a mirror", WALLS, asked_in_world("ball")),
    (
        "place nodes under a mirror",
        WALLS
        + [
            ("xform", ["ball"], dict(WORLD, rotation=[10, 20, 30])),
            ("xform", ["ball"], dict(WORLD, translation=[5, 6, 7])),
            ("xform", ["tip"], {"matrix": [-1, 0, 0, 0] + TURNED[4:]}),
        ],
        values_of("ball", *PLACES) + values_of("tip", "shear", *PLACES),
    ),
    (
        "match a node to one under a mirror",
        WALLS + [("matchTransform", ["tip", "ball"], {})],
        values_of("tip", "shear", *PLACES),
    ),
    (
        "match a node under a mirror",
        WALLS + PIVOTED + [("matchTransform", ["ball", "tip"], {})],
        values_of("ball", "shear", *PLACES),
    ),
    (
        "match a node with pivots",
        WALLS + PIVOTED + [("matchTransform", ["tip", "ball"], {})],
        values_of("tip", *PLACES) + values_of("tip", "rotatePivot", "scalePivot"),
    ),
    (
        "match pivots alone",
        WALLS + PIVOTED + [("matchTransform", ["tip", "ball"], {"pivots": True})],
        values_of("tip", "translate", "rotatePivot", "scalePivot")
        + values_of("tip", "rotatePivotTranslate", "scalePivotTranslate"),
    ),
    (
        "match one axis",
        WALLS
        + [
            ("matchTransform", ["tip", "ball"], {"positionX": True, "rotationZ": True}),
            ("matchTransform", ["ball", "wall"], {"scaleY": True}),
        ],
        values_of("tip", *PLACES) + values_of("ball", *PLACES),
    ),
    (
        "match joints",
        JOINT_CHAINS + [("matchTransform", ["knee", "head"], {})],
        values_of("knee", *PLACES),
    ),
    (
        "match a joint in another rotate order",
        JOINT_CHAINS
        + [
            ("setAttr", ["knee.segmentScaleCompensate", False], {}),
            ("matchTransform", ["head", "knee"], {}),
        ],
        values_of("head", *PLACES),
    ),
    (
        "match a node and what it holds",
        WALLS + [("matchTransform", ["wall", "ball", "tip"], {})],
        values_of("wall", *PLACES) + values_of("ball", *PLACES),
    ),
    (
        "match the selection",
        WALLS
        + [
            ("select", ["ball"], {}),
            ("matchTransform", ["tip"], {}),
            ("matchTransform", ["tip.translateX", "ball"], {}),
            ("select", ["tip", "ball"], {}),
            ("matchTransform", [], {"position": True}),
        ],
        values_of("tip", *PLACES),
    ),
    (
        "constrain to a node under a mirror",
        WALLS
        + transforms("end", "low")
        + [
            ("orientConstraint", ["ball", "end"], {}),
            ("scaleConstraint", ["ball", "end"], {}),
            ("parentConstraint", ["ball", "low"], {"maintainOffset": True}),
            set_attr("wall.rotate", 70, -20, 10),
        ],
        values_of("end", *PLACES) + values_of("low", *PLACES),
    ),
    (
        "turn nodes in the world",
        WALLS
        + [
            ("xform", ["ball"], dict(RELATIVE_WORLD, rotation=[25, -10, 40])),
            set_attr("tip.rotateOrder", 4),
            ("xform", ["tip"], dict(RELATIVE_WORLD, rotation=[25, -10, 40])),
        ],
        values("ball.rotate", "tip.rotate"),
    ),
    (
        "place nodes by a relative matrix",
        WALLS
        + PIVOTED
        + [
            ("xform", ["ball"], dict(RELATIVE_WORLD, matrix=TURNED)),
            ("xform", ["tip"], {"relative": True, "matrix": TURNED}),
        ],
        values_of("ball", "shear", *PLACES)
        + values_of("tip", *PLACES)
        + values_of("tip", "rotatePivotTranslate", "scalePivotTranslate"),
    ),
    (
        "place a joint by a matrix",
        JOINT_CHAINS
        + [
            ("xform", ["knee"], {"matrix": TURNED}),
            ("xform", ["head"], dict(WORLD, matrix=TURNED)),
        ],
        values_of("knee", *PLACES) + values_of("head", *PLACES),
    ),
    (
        "read plugs of a pattern",
        THREE + [("aliasAttr", ["lift", "k2.translateY"], {})],
        [
            ("getAttr", ["k?.translateX"], {}),
            ("getAttr", ["k?.tx", "k1.tx"], {}),
            ("getAttr", ["k*.translate"], {}),
            ("getAttr", ["k?.rotateOrder"], {"asString": True}),
            ("getAttr", ["k?.translateX"], {"lock": True}),
            ("getAttr", ["k1.translateX", "k1.translateY"], {}),
            ("getAttr", ["k?.nothing"], {}),
            ("ls", ["k?.tx"], {}),
            ("ls", ["k?.tx", "k1"], {}),
            ("ls", ["k?.nothing"], {}),
            ("listAttr", ["k?.translate"], {}),
            ("nodeType", ["k1", "k2"], {}),
            ("xform", ["k?"], {"query": True, "translation": True}),
        ],
    ),
    (
        "set plugs of a pattern",
        THREE
        + [
            ("setAttr", ["k?.translateX", 10, 11, 12], {}),
            ("setAttr", ["k?.scale", 1, 2, 3, 4, 5, 6, 7, 8, 9], {}),
            ("setAttr", ["k?.translateY", 5], {}),
            ("setAttr", ["k?.visibility"], {"keyable": False}),
            ("setAttr", ["k2.translateZ"], {"lock": True}),
            ("setAttr", ["k?.translateZ", 1, 2, 3], {}),
        ],
        [
            ("getAttr", ["k?.translate"], {}),
            ("getAttr", ["k?.scale"], {}),
            ("getAttr", ["k?.visibility"], {"keyable": True}),
        ],
    ),
    (
        "connect plugs of a pattern",
        THREE
        + [
            ("createNode", ["transform"], {"name": "ball"}),
            ("connectAttr", ["k?.translateX", "ball.translateX"], {}),
            ("connectAttr", ["ball.translateY", "k?.translateY"], {}),
            ("select", ["k?.translateZ"], {}),
        ],
        [
            ("listConnections", ["k?.translateX"], {"plugs": True}),
            ("listConnections", ["ball"], {"plugs": True, "connections": True}),
            ("ls", [], {"selection": True}),
        ],
    ),
    (
        "key plugs of a pattern",
        THREE
        + [
            ("setKeyframe", ["k?.translateX"], {"time": 1}),
            ("setKeyframe", ["k?.translateX"], {"time": 5, "value": 2}),
            ("cutKey", ["k?.translateX"], {"time": (5, 5)}),
        ],
        [
            ("keyframe", ["k?.translateX"], {"query": True, "valueChange": True}),
            ("keyframe", ["k?"], {"query": True, "name": True}),
            ("listConnections", ["k?.translateX"], {"type": "animCurve"}),
        ],
    ),
    (
        "place the members of sets",
        THREE
        + [
            ("createNode", ["lambert"], {"name": "paint"}),
            ("sets", ["k1", "k2"], {"name": "inside"}),
            ("sets", ["inside", "k3"], {"name": "outside"}),
            ("sets", [], {"name": "nothing", "empty": True}),
            ("select", [], {"clear": True}),
            ("move", [1, 0, 0, "inside"], {"relative": True}),
            ("move", [0, 1, 0, "outside"], {"relative": True}),
            ("rotate", [10, 0, 0, "nothing"], {"relative": True}),
            ("scale", [2, 1, 1, "paint"], {"relative": True}),
            ("xform", ["outside"], {"rotation": [10, 20, 30]}),
        ],
        [
            ("getAttr", ["k?.translate"], {}),
            ("getAttr", ["k?.rotate"], {}),
            ("xform", ["nothing"], {"query": True, "translation": True}),
        ],
    ),
    ("list the history of plugs", HISTORY, histories("end.rotateX", "ball.translateY")),
    (
        "list the history of nodes that share some",
        HISTORY,
        histories("end", "tip", "times", "ball")
        + [
            ("listHistory", ["ball", "end"], {}),
            ("listHistory", ["end", "tip"], {"pruneDagObjects": True}),
            ("listHistory", ["ball.nothing"], {}),
        ],
    ),
]


def pivoted_joint(name, parent):
    """A joint with every pivot value under a joint scaled apart."""
    return [
        ("createNode", ["joint"], {"name": parent}),
        ("createNode", ["joint"], {"name": name, "parent": parent}),
        ("connectAttr", [parent + ".scale", name + ".inverseScale"], {}),
        set_attr(name + ".jointOrient", 5, 6, 7),
        set_attr(name + ".rotatePivot", 2, 1, 4),
        set_attr(name + ".scalePivot", 1, 1, 2),
        set_attr(name + ".rotatePivotTranslate", 1, 2, 1),
        set_attr(name + ".scalePivotTranslate", 2, 0, 1),
    ]


# A joint with pivots, a transform under it and one beside
PIVOTED_JOINT = (
    pivoted_joint("limb", "stem")
    + transforms("leaf", "goal")
    + [("parent", ["leaf", "limb"], {})]
    + placed("stem", (1, 0, 2), (5, 15, 25), (1, 2, 3))
    + placed("limb", (1, 2, 3), (10, 20, 30), (1, 2, 3))
    + placed("goal", (3, 4, 5), (13, 24, 35), (1, 1, 1))
    + [set_attr("leaf.translate", 1, 1, 1)]
)
PIVOT_PLACES = PLACES + (
    "rotatePivot",
    "scalePivot",
    "rotatePivotTranslate",
    "scalePivotTranslate",
)


def asked_pivots(name):
    """What `xform` gives of the pivots of a node, in the world and not."""
    asked = []
    for flag in ("translation", "rotatePivot", "scalePivot", "pivots", "matrix"):
        for world in (True, False):
            space = {"query": True, "worldSpace": world, "objectSpace": not world}
            space[flag] = True
            asked.append(("xform", [name], space))
    return asked


FLAT_PAIR = transforms("wall", "tip") + [
    ("createNode", ["transform"], {"name": "ball", "parent": "wall"}),
    set_attr("ball.translate", 1, 2, 3),
]
SHARED = [("polyCube", [], {"name": "k1", "constructionHistory": False})]
CASES["points"] += [
    (
        "a joint with pivots",
        PIVOTED_JOINT,
        asked_pivots("limb") + asked_in_world("leaf") + values("limb.matrix"),
    ),
    (
        "a joint with pivots, no segment scale",
        PIVOTED_JOINT + [set_attr("limb.segmentScaleCompensate", False)],
        asked_pivots("limb") + asked_in_world("leaf"),
    ),
    (
        "match a joint with pivots",
        PIVOTED_JOINT + [("matchTransform", ["limb", "goal"], {})],
        values_of("limb", *PIVOT_PLACES),
    ),
    (
        "match to a joint with pivots",
        PIVOTED_JOINT + [("matchTransform", ["goal", "limb"], {})],
        values_of("goal", *PIVOT_PLACES),
    ),
    (
        "turn and scale a joint about a point",
        PIVOTED_JOINT
        + [
            ("rotate", [1, 2, 3, "limb"], {"pivot": (1, 2, 3)}),
            ("rotate", [4, 5, 6, "limb"], {"pivot": (1, 2, 3), "relative": True}),
            ("scale", [2, 3, 4, "limb"], {"pivot": (1, 2, 3), "relative": True}),
        ],
        values_of("limb", *PIVOT_PLACES),
    ),
    (
        "constrain a joint with pivots",
        pivoted_joint("limb", "stem")
        + transforms("goal")
        + placed("stem", (1, 0, 2), (5, 15, 25), (1, 2, 3))
        + placed("limb", (1, 2, 3), (10, 20, 30), (1, 2, 3))
        + placed("goal", (3, 4, 5), (13, 24, 35), (1, 1, 1))
        + [
            ("parentConstraint", ["goal", "limb"], {"maintainOffset": True}),
            set_attr("goal.translate", 5, 1, 2),
        ],
        values_of("limb", *PIVOT_PLACES),
    ),
    (
        "change a rotate order and keep the angles",
        transforms("ball", "tip")
        + [
            set_attr("ball.rotate", 10, 20, 30),
            set_attr("tip.rotate", 10, 20, 30),
            ("xform", ["ball"], {"rotateOrder": "zyx", "preserve": False}),
            ("xform", ["tip"], {"rotateOrder": "zyx", "preserve": True}),
        ],
        values("ball.rotate", "tip.rotate", "ball.rotateOrder", "tip.rotateOrder"),
    ),
    (
        "place nodes scaled to nothing",
        FLAT_PAIR
        + [
            set_attr("wall.scale", 0, 1, 1),
            set_attr("tip.scale", 1, 0, 2),
            ("move", [1, 0, 0, "tip"], {"relative": True}),
        ],
        values("wall.scale", "wall.matrix", "tip.matrix", "tip.translate")
        + values("ball.worldMatrix[0]", "tip.inverseMatrix"),
    ),
    (
        "give too many numbers",
        transforms("ball")
        + [
            set_attr("ball.translate", 1, 2, 3, 4),
            set_attr("ball.rotate", 1, 2, 3, 4, 5),
            set_attr("ball.scaleX", 2, 3),
            set_attr("ball.scaleY", 2, 3, 4),
        ],
        values("ball.translate", "ball.rotate", "ball.scale"),
    ),
    (
        "name components and handles",
        SHARED,
        [
            ("objExists", ["k1.vtx[0]"], {}),
            ("objExists", ["k1.vtx[99]"], {}),
            ("objExists", ["k1.vtx[2:99]"], {}),
            ("objExists", ["k1.cv[0]"], {}),
            ("objExists", ["k1.rotatePivot"], {}),
            ("objExists", ["k1.intermediateObject"], {}),
            ("objExists", ["k1.nothing"], {}),
            ("objectType", ["k1.translateX"], {}),
            ("nodeType", ["k1.translateX"], {}),
            ("listRelatives", ["k1.translateX"], {"parent": True}),
            ("listRelatives", ["k1.rotatePivot"], {"parent": True}),
            ("listRelatives", ["k1.nothing"], {}),
        ],
    ),
    (
        "name nodes twice for sets",
        transforms("k1", "k2")
        + [
            ("sets", ["k1", "k1", "k2"], {"name": "inside"}),
            ("sets", ["k1", "k1"], {"addElement": "inside"}),
            ("sets", ["k2", "k2"], {"remove": "inside"}),
        ],
        [
            ("sets", ["inside"], {"query": True}),
            ("sets", ["inside"], {"query": True, "size": True}),
        ],
    ),
    (
        "key through two blends",
        transforms("ball", "goal", "rest")
        + placed("goal", (4, 5, 6), (40, 5, 60), (1, 1, 1))
        + placed("rest", (7, 8, 9), (10, 5, 20), (1, 1, 1))
        + keys_of("ball.translateX", (1, 2), (9, 12))
        + [
            ("pointConstraint", ["goal", "ball"], {}),
            ("parentConstraint", ["rest", "ball"], {}),
            ("currentTime", [1], {"edit": True}),
            ("setKeyframe", ["ball.translateX"], {"time": 5, "value": 3}),
        ],
        [
            ("keyframe", ["ball"], {"query": True, "name": True}),
            ("keyframe", ["ball"], {"query": True, "valueChange": True}),
            ("listConnections", ["ball"], {"plugs": True, "destination": False}),
        ],
    ),
]


def loaded(*nodes):
    """References of the scene loaded, one after the other."""
    return [("file", [], {"loadReference": name}) for name in nodes]


def of_file(name, **flags):
    """`file` on a file next to the scene."""
    return ("file", ["$PY_MAYA_SAMPLES/" + name], flags)


def referenced(name, namespace, **flags):
    return of_file(name, reference=True, namespace=namespace, **flags)


def asked_reference(name):
    """What Maya tells of a reference and of the edits on it."""
    asked = [("referenceQuery", [name], {flag: True}) for flag in REFERENCE_FLAGS]
    return asked + [
        ("referenceQuery", [name], {"nodes": True, "dagPath": True}),
        ("referenceQuery", [name], {"editNodes": True}),
        ("referenceQuery", [name], {"editAttrs": True}),
        ("listConnections", [name], {"connections": True, "plugs": True}),
    ]


REFERENCE_FLAGS = (
    "isLoaded",
    "filename",
    "namespace",
    "nodes",
    "editStrings",
    "topReference",
)
STAGED = [
    ("ls", [], {"references": True}),
    ("ls", [], {"dagObjects": True, "long": True}),
    ("ls", [], {"referencedNodes": True}),
    ("file", [], {"query": True, "reference": True}),
    ("namespaceInfo", [], {"listOnlyNamespaces": True, "recurse": True}),
]
IN_STAGE = STAGED + asked_reference("aRN") + asked_reference("bRN")
OF_A = values(
    "a:ctl.translate",
    "a:ctl.size",
    "a:ctl.mode",
    "a:ctl.label",
    "a:tip.rotate",
    "a:tip.scaleX",
    "a:tip.note",
    "a:crate.rotateZ",
    "a:paint.color",
    "a:in:refCube.translate",
    "a:in:refCube.scaleY",
    "lamp.translate",
) + [
    ("listConnections", [name], {"connections": True, "plugs": True})
    for name in ("a:ctl", "a:tip", "a:crate", "lamp", "mine", "a:picks")
]
OF_B = values(
    "b:ctl.size",
    "b:tip.translateY",
    "b:tip.scaleX",
    "b:tip.worldMatrix",
    "floor.translate",
) + [
    ("getAttr", ["b:ctl.scaleX"], {"lock": True}),
    ("listConnections", ["b:tip"], {"connections": True, "plugs": True}),
    ("listRelatives", ["shelf"], {"allDescendents": True, "fullPath": True}),
]
ONE = {"source": False, "destination": True, "plugs": True}
A, B, BOTH = loaded("aRN"), loaded("bRN"), loaded("aRN", "bRN")
REMOVE_ALL = {"removeEdits": True, "failedEdits": True, "successfulEdits": True}
CASES["stage"] = [
    ("open with nothing loaded", [], IN_STAGE),
    ("load a reference", A, IN_STAGE + OF_A),
    ("load both references", BOTH, IN_STAGE + OF_A + OF_B),
    ("load them the other way round", loaded("bRN", "aRN"), IN_STAGE + OF_A + OF_B),
    ("load by path", [of_file("prop.ma", loadReference=True)], IN_STAGE),
    (
        "load the reference only",
        [("file", [], {"loadReference": "aRN", "loadReferenceDepth": "topOnly"})],
        IN_STAGE,
    ),
    (
        "load and ask for the new nodes",
        [("file", [], {"loadReference": "aRN", "returnNewNodes": True})],
        STAGED,
    ),
    (
        "load another file",
        [("file", ["$PY_MAYA_SAMPLES/ref_child.ma"], {"loadReference": "aRN"})],
        STAGED + asked_reference("aRN"),
    ),
    ("load a missing reference", loaded("zzRN"), STAGED),
    (
        "unload a reference",
        BOTH + [("file", [], {"unloadReference": "aRN"})],
        IN_STAGE + OF_B + values("lamp.translate", "b:ctl.size"),
    ),
    (
        "unload and load again",
        BOTH + [("file", [], {"unloadReference": "bRN"})] + B,
        IN_STAGE + OF_A + OF_B,
    ),
    (
        "unload a reference in a reference",
        A + [("file", [], {"unloadReference": "a:inRN"})],
        STAGED + asked_reference("aRN") + asked_reference("a:inRN"),
    ),
    (
        "set values on referenced nodes",
        A
        + [
            set_attr("a:ctl.translate", 7, 8, 9),
            set_attr("a:ctl.rotateX", 45),
            set_attr("a:ctl.mode", 1),
            set_attr("a:ctl.label", "mid", type="string"),
            set_attr("a:paint.color", 1, 0, 0, type="double3"),
            set_attr("a:in:refCube.translateZ", 3),
            set_attr("a:ctl.scaleZ", lock=True),
            set_attr("a:ctl.visibility", keyable=False),
        ],
        asked_reference("aRN") + asked_reference("a:inRN") + OF_A,
    ),
    (
        "set a value back",
        A + [set_attr("a:ctl.size", 1.5), set_attr("a:ctl.translate", 0, 2, 0)],
        asked_reference("aRN") + OF_A,
    ),
    (
        "set the default of a referenced value",
        A + [set_attr("a:ctl.scaleY", 1), set_attr("a:tip.visibility", True)],
        asked_reference("aRN"),
    ),
    (
        "add and delete attributes of referenced nodes",
        A
        + [
            (
                "addAttr",
                ["a:ctl"],
                {"longName": "mood", "attributeType": "enum", "enumName": "a:b=4"},
            ),
            ("addAttr", ["a:crate"], {"longName": "word", "dataType": "string"}),
            set_attr("a:crate.word", "said", type="string"),
            ("deleteAttr", ["a:tip.note"], {}),
        ],
        asked_reference("aRN")
        + [
            ("listAttr", ["a:ctl"], {"userDefined": True}),
            ("listAttr", ["a:tip"], {"userDefined": True}),
            ("getAttr", ["a:crate.word"], {}),
        ],
    ),
    (
        "delete an attribute of the file",
        A + [("deleteAttr", ["a:ctl.mode"], {})],
        asked_reference("aRN"),
    ),
    (
        "connect referenced nodes",
        BOTH
        + [
            ("connectAttr", ["a:ctl.rotate", "floor.rotate"], {}),
            ("connectAttr", ["shelf.scale", "a:ctl.scale"], {}),
            ("connectAttr", ["a:tip.translateY", "b:in:refCube.translateY"], {}),
            ("connectAttr", ["a:ctl.scaleX", "a:tip.scaleY"], {}),
        ],
        asked_reference("aRN")
        + asked_reference("bRN")
        + OF_A
        + [
            (
                "listConnections",
                ["floor", "shelf"],
                {"connections": True, "plugs": True},
            )
        ],
    ),
    (
        "break the connections of a reference",
        BOTH
        + [
            ("disconnectAttr", ["a:ctl.translate", "lamp.translate"], {}),
            ("disconnectAttr", ["lamp.rotate", "a:tip.rotate"], {}),
            ("disconnectAttr", ["a:ctl.size", "a:tip.scaleX"], {}),
            ("disconnectAttr", ["a:ctl.size", "b:ctl.size"], {}),
        ],
        asked_reference("aRN") + asked_reference("bRN") + OF_A,
    ),
    (
        "break a connection and make it again",
        A
        + [
            ("disconnectAttr", ["a:ctl.size", "a:tip.scaleX"], {}),
            ("connectAttr", ["a:ctl.size", "a:tip.scaleX"], {}),
        ],
        asked_reference("aRN") + OF_A,
    ),
    (
        "put a connection in place of one",
        A + [("connectAttr", ["shelf.scaleX", "a:tip.scaleX"], {"force": True})],
        asked_reference("aRN") + OF_A,
    ),
    (
        "move nodes between references and the scene",
        BOTH
        + [
            ("parent", ["a:root", "floor"], {}),
            ("parent", ["shelf", "a:ctl"], {}),
            ("parent", ["extra"], {"world": True}),
        ],
        IN_STAGE,
    ),
    (
        "parent a referenced node back",
        B + [("parent", ["b:root"], {"world": True})],
        STAGED + asked_reference("bRN") + OF_B,
    ),
    (
        "parent under a loaded node then unload",
        A
        + [("parent", ["floor", "a:tip"], {"relative": True})]
        + [("file", [], {"unloadReference": "aRN"})],
        STAGED + asked_reference("aRN"),
    ),
    (
        "edit what a reference holds",
        A
        + [
            ("rename", ["a:ctl", "other"], {}),
            ("delete", ["a:tip"], {}),
            ("lockNode", ["a:tip"], {"lock": True}),
            ("parent", ["a:tip", "a:root"], {"shape": True}),
        ],
        STAGED + asked_reference("aRN"),
    ),
    (
        "key a referenced plug",
        A
        + [
            ("setKeyframe", ["a:ctl.rotateY"], {"time": 1, "value": 5}),
            ("setKeyframe", ["a:ctl.rotateY"], {"time": 9, "value": 25}),
        ],
        asked_reference("aRN")
        + [
            ("keyframe", ["a:ctl.rotateY"], {"query": True, "valueChange": True}),
            ("getAttr", ["a:ctl.rotateY"], {"time": 5}),
            ("ls", [], {"type": "animCurve"}),
        ],
    ),
    (
        "make a set of referenced nodes",
        A + [("sets", ["a:ctl", "a:tip", "lamp"], {"name": "chosen"})],
        [("sets", ["chosen"], {"query": True})] + asked_reference("aRN"),
    ),
    (
        "constrain to a referenced node",
        A + [("pointConstraint", ["a:tip", "shelf"], {"name": "held"})],
        values("shelf.translate") + asked_reference("aRN"),
    ),
    ("reference a file", [referenced("prop.ma", "c")], STAGED + asked_reference("cRN")),
    (
        "reference a file and ask for its nodes",
        [referenced("prop.mb", "c", returnNewNodes=True)],
        STAGED,
    ),
    (
        "reference a file into a used namespace",
        A + [referenced("ref_child.ma", "a"), referenced("ref_child.ma", "lamp")],
        STAGED,
    ),
    (
        "reference a file with a prefix",
        [
            of_file(
                "ref_child.ma",
                reference=True,
                renamingPrefix="pre",
                defaultNamespace=True,
            ),
            of_file("ref_child.ma", reference=True, renamingPrefix="post"),
        ],
        STAGED + asked_reference("preRN"),
    ),
    (
        "reference a file merging namespaces",
        A + [referenced("ref_child.ma", "a", mergeNamespacesOnClash=True)],
        STAGED,
    ),
    (
        "reference a file into the root namespace",
        [referenced("ref_child.ma", ":", mergeNamespacesOnClash=True)],
        STAGED,
    ),
    (
        "reference a file under a group",
        [referenced("prop.ma", "c", groupReference=True, groupName="held")],
        STAGED + asked_reference("cRN"),
    ),
    (
        "reference a file without loading it",
        [referenced("ref_child.ma", "c", deferReference=True)],
        STAGED + asked_reference("cRN"),
    ),
    (
        "reference a file under a node name",
        [referenced("ref_child.ma", "c", referenceNode="held")],
        STAGED + asked_reference("held"),
    ),
    ("reference a missing file", [referenced("missing.ma", "c")], STAGED),
    (
        "reference a file in a namespace",
        [
            ("namespace", [], {"add": "cur"}),
            ("namespace", [], {"set": "cur"}),
            referenced("ref_child.ma", "c"),
            ("setAttr", ["cur:c:refCube.translateX", 2], {}),
            ("namespace", [], {"set": ":"}),
        ],
        STAGED,
    ),
    (
        "give references another namespace",
        BOTH
        + [
            ("namespace", [], {"rename": ["a", "z"]}),
            of_file("prop.mb", edit=True, namespace="y"),
        ],
        IN_STAGE,
    ),
    (
        "give an unloaded reference another namespace",
        [of_file("prop.mb", edit=True, namespace="y")],
        STAGED,
    ),
    (
        "remove a loaded reference",
        BOTH + [("file", [], {"removeReference": True, "referenceNode": "aRN"})],
        STAGED
        + asked_reference("bRN")
        + OF_B
        + values("lamp.translate", "b:ctl.size")
        + [("sets", ["mine"], {"query": True})],
    ),
    (
        "remove a reference that drives a constraint",
        B + [("file", [], {"removeReference": True, "referenceNode": "bRN"})],
        STAGED + asked_reference("aRN") + values("floor.translate"),
    ),
    (
        "remove an unloaded reference",
        [("file", [], {"removeReference": True, "referenceNode": "bRN"})],
        STAGED + asked_reference("aRN") + values("floor.translate"),
    ),
    (
        "remove both references",
        BOTH
        + [
            of_file("prop.ma", removeReference=True),
            of_file("prop.mb", removeReference=True),
        ],
        STAGED,
    ),
    (
        "remove a reference in a reference",
        A + [("file", [], {"removeReference": True, "referenceNode": "a:inRN"})],
        STAGED,
    ),
    (
        "import a reference",
        BOTH + [("file", [], {"importReference": True, "referenceNode": "aRN"})],
        STAGED + asked_reference("bRN") + asked_reference("a:inRN") + OF_A + OF_B,
    ),
    (
        "import references one in the other",
        A
        + [
            of_file("prop.ma", importReference=True),
            ("file", [], {"importReference": True, "referenceNode": "a:inRN"}),
        ],
        STAGED + OF_A,
    ),
    (
        "import an unloaded reference",
        [("file", [], {"importReference": True, "referenceNode": "aRN"})],
        STAGED,
    ),
    (
        "clean an unloaded reference",
        [("file", [], {"cleanReference": "aRN"})] + A,
        IN_STAGE + OF_A,
    ),
    (
        "clean a loaded reference",
        A + [("file", [], {"cleanReference": "aRN"})],
        STAGED + asked_reference("aRN"),
    ),
    (
        "remove the value edits of a loaded node",
        A + [("referenceEdit", ["a:ctl"], dict(REMOVE_ALL, editCommand="setAttr"))],
        asked_reference("aRN") + OF_A,
    ),
    (
        "remove the edits of a loaded reference",
        A + [("referenceEdit", ["aRN"], dict(REMOVE_ALL))],
        STAGED + asked_reference("aRN") + OF_A,
    ),
    (
        "remove the connection edits of a loaded reference",
        A + [("referenceEdit", ["aRN"], dict(REMOVE_ALL, editCommand="connectAttr"))],
        asked_reference("aRN") + OF_A,
    ),
]
# Enums whose fields do not start at 0, and numbers held in 32 bits
CASES["units"] += [
    (
        "add enums out of order",
        [
            (
                "addAttr",
                ["posed"],
                {"longName": "late", "attributeType": "enum", "enumName": "b=4:a=2"},
            ),
            (
                "addAttr",
                ["posed"],
                {
                    "longName": "below",
                    "attributeType": "enum",
                    "enumName": "a=5:b=-3:c",
                    "defaultValue": 9,
                },
            ),
            (
                "addAttr",
                ["posed"],
                {"longName": "blank", "attributeType": "enum", "defaultValue": 3},
            ),
            (
                "addAttr",
                ["posed"],
                {"longName": "grown", "attributeType": "enum", "enumName": "a:b"},
            ),
            ("addAttr", ["posed.grown"], {"edit": True, "enumName": "z:b=5:c=2:d"}),
        ],
        [
            (command, args, flags)
            for name in ("late", "below", "blank", "grown")
            for command, args, flags in (
                ("addAttr", ["posed." + name], {"query": True, "enumName": True}),
                ("addAttr", ["posed." + name], {"query": True, "defaultValue": True}),
                ("attributeQuery", [name], {"node": "posed", "listEnum": True}),
                ("attributeQuery", [name], {"node": "posed", "range": True}),
                ("getAttr", ["posed." + name], {}),
            )
        ],
    ),
    (
        "set lengths and angles held in 32 bits",
        [
            ("addAttr", ["posed"], {"longName": name, "attributeType": kind})
            for name, kind in (("reach", "floatLinear"), ("lean", "floatAngle"))
        ]
        + [set_attr("posed.reach", 0.1), set_attr("posed.lean", 45)],
        values("posed.reach", "posed.lean"),
    ),
]


def unloaded(*nodes):
    """References of the scene unloaded, one after the other."""
    return [("file", [], {"unloadReference": name}) for name in nodes]


def joined_to(name):
    return ("listConnections", [name], {"connections": True, "plugs": True})


ALL_DEPTHS = {"loadReferenceDepth": "all"}
CASES["stage"] += [
    (
        "load everything under two references",
        [("file", [], dict(ALL_DEPTHS, loadReference=name)) for name in ("aRN", "bRN")],
        IN_STAGE + asked_reference("a:inRN") + asked_reference("b:inRN"),
    ),
    (
        "load the reference under another, then unload it",
        BOTH + loaded("b:inRN") + unloaded("a:inRN"),
        IN_STAGE + asked_reference("a:inRN") + asked_reference("b:inRN"),
    ),
    (
        "put nodes under several loaded ones then unload",
        A
        + [
            ("parent", ["lamp", "a:ctl"], {"relative": True}),
            ("createNode", ["transform"], {"name": "late", "parent": "a:tip"}),
            ("parent", ["shelf", "a:root"], {"relative": True}),
        ]
        + unloaded("aRN"),
        IN_STAGE,
    ),
    (
        "take a node out from under a loaded one",
        A
        + [("parent", ["extra"], {"world": True, "relative": True})]
        + unloaded("aRN"),
        IN_STAGE,
    ),
    (
        "connect two references and unload one",
        BOTH
        + [
            ("connectAttr", ["a:tip.translate", "b:tip.rotatePivot"], {}),
            ("connectAttr", ["b:paint.color", "a:paint.transparency"], {}),
        ]
        + unloaded("bRN"),
        IN_STAGE
        + [
            joined_to("aRN"),
            joined_to("bRN"),
            joined_to("a:paint"),
            joined_to("a:tip"),
        ],
    ),
    (
        "connect two references, unload both and load them",
        BOTH
        + [("connectAttr", ["a:tip.translate", "b:tip.rotatePivot"], {})]
        + unloaded("bRN", "aRN")
        + loaded("bRN", "aRN"),
        IN_STAGE + OF_A + OF_B,
    ),
    (
        "constrain to a referenced node and another, then remove it",
        A
        + [
            set_attr("shelf.translateX", 4),
            ("pointConstraint", ["a:tip", "shelf", "lamp"], {"name": "held"}),
            ("file", [], {"removeReference": True, "referenceNode": "aRN"}),
        ],
        STAGED
        + values("lamp.translate", "held.restTranslate")
        + [
            joined_to("held"),
            ("pointConstraint", ["held"], {"query": True, "targetList": True}),
            ("pointConstraint", ["held"], {"query": True, "weightAliasList": True}),
        ],
    ),
    (
        "name nodes like the namespaces of references",
        A
        + [
            ("createNode", ["transform"], {"name": "a"}),
            ("rename", ["lamp", "a"], {}),
            ("rename", ["shelf", "b"], {}),
            ("namespace", [], {"add": "floor"}),
        ],
        STAGED,
    ),
    (
        "reference a file twice and remove the first",
        [
            referenced("ref_child.ma", "c"),
            referenced("ref_child.ma", "c"),
            ("file", [], {"removeReference": True, "referenceNode": "cRN"}),
            referenced("ref_child.ma", "d"),
        ],
        STAGED + asked_reference("cRN1") + asked_reference("dRN"),
    ),
    (
        "rename the namespace of a loaded reference",
        A + [("namespace", [], {"rename": ["a", "zed"]})],
        IN_STAGE + values("zed:ctl.translate"),
    ),
    (
        "rename the namespace of a loaded reference then unload it",
        A + [("namespace", [], {"rename": ["a", "zed"]})] + unloaded("aRN"),
        IN_STAGE,
    ),
    (
        "add attributes to a loaded node, unload and load",
        A
        + [
            (
                "addAttr",
                ["a:ctl"],
                {"longName": "gain", "attributeType": "double", "keyable": True},
            ),
            ("addAttr", ["a:ctl"], {"longName": "word", "dataType": "string"}),
            ("connectAttr", ["a:ctl.gain", "lamp.scaleX"], {}),
            set_attr("a:ctl.gain", 3),
        ]
        + unloaded("aRN")
        + A,
        IN_STAGE + values("a:ctl.gain", "a:ctl.word", "lamp.scaleX"),
    ),
    (
        "edit a node of a reference in a reference",
        A
        + [
            set_attr("a:in:refCube.translateZ", 7),
            ("setAttr", ["a:in:refCube.rotateX"], {"lock": True}),
            ("connectAttr", ["lamp.scaleX", "a:in:refCube.scaleZ"], {}),
        ]
        + unloaded("aRN")
        + A,
        IN_STAGE + asked_reference("a:inRN") + OF_A,
    ),
    (
        "delete a node that holds a referenced one",
        BOTH + [("delete", ["shelf"], {})],
        IN_STAGE,
    ),
    (
        "delete a node a loaded reference is connected to",
        A + [("delete", ["lamp"], {})],
        IN_STAGE + values("a:tip.rotate"),
    ),
    (
        "reference a file with everything under it",
        [referenced("prop.ma", "c", **ALL_DEPTHS)],
        STAGED + asked_reference("cRN") + asked_reference("c:inRN"),
    ),
    (
        "reference a file, change it and unload it",
        [
            referenced("prop.ma", "c"),
            set_attr("c:ctl.translateX", 5),
            ("parent", ["c:root", "shelf"], {"relative": True}),
            ("group", ["shelf"], {"name": "above"}),
        ]
        + unloaded("cRN"),
        STAGED + asked_reference("cRN"),
    ),
    (
        "import a reference another one is connected to",
        BOTH + [("file", [], {"importReference": True, "referenceNode": "aRN"})],
        STAGED + asked_reference("bRN") + [joined_to("b:ctl"), joined_to("floorPoint")],
    ),
]


def targeted(how, edits):
    """A case of a point constraint of two targets, `held`, apart from the
    node it drives."""
    made = [
        ("createNode", ["transform"], {"name": n}) for n in ("one", "two", "driven")
    ]
    made += [set_attr("one.translateX", 3), set_attr("two.translateY", 4)]
    made.append(("pointConstraint", ["one", "two", "driven"], {"name": "held"}))
    asked = [
        ("ls", ["held", "one", "two", "driven"], {}),
        joined_to("held"),
        ("pointConstraint", ["held"], {"query": True, "targetList": True}),
        ("pointConstraint", ["held"], {"query": True, "weightAliasList": True}),
        ("listAttr", ["held"], {"userDefined": True}),
    ]
    asked += values("driven.translate", "held.restTranslate")
    return (how, made + edits, asked)


TARGET_PLUGS = (
    ("translate", "targetTranslate"),
    ("rotatePivot", "targetRotatePivot"),
    ("rotatePivotTranslate", "targetRotateTranslate"),
    ("parentMatrix[0]", "targetParentMatrix"),
)
BROKEN = [
    ("disconnectAttr", ["one." + source, "held.target[0]." + target], {})
    for source, target in TARGET_PLUGS
]
CASES["names"] += [
    targeted("break every connection of a target", BROKEN),
    targeted("break a connection of a target", BROKEN[:1]),
    targeted("delete the targets of a constraint", [("delete", ["one"], {})]),
    targeted(
        "leave a constraint no weight",
        [
            ("setAttr", ["held.restTranslate", 7, 8, 9], {}),
            set_attr("held.oneW0", 0),
            set_attr("held.twoW1", 0),
        ],
    ),
    targeted(
        "leave a constraint no weight nor rest position",
        [
            set_attr("held.enableRestPosition", 0),
            set_attr("held.oneW0", 0),
            set_attr("held.twoW1", 0),
        ],
    ),
    targeted(
        "delete the node of a constraint under another",
        [("parent", ["held", "two"], {"relative": True}), ("delete", ["driven"], {})],
    ),
    (
        "break connections that leave a value",
        [
            ("createNode", ["transform"], {"name": "from"}),
            ("createNode", ["transform"], {"name": "into"}),
            ("createNode", ["choice"], {"name": "pick"}),
            ("createNode", ["multMatrix"], {"name": "times"}),
            set_attr("from.translateX", 3),
        ]
        + [
            (command, [source, target], {})
            for source, target in (
                ("from.worldMatrix[0]", "into.offsetParentMatrix"),
                ("from.worldMatrix[0]", "times.matrixIn[1]"),
                ("from.translate", "pick.input[2]"),
                ("from.translateX", "into.scaleX"),
            )
            for command in ("connectAttr", "disconnectAttr")
        ],
        values("into.offsetParentMatrix", "into.scaleX")
        + [
            ("getAttr", ["times.matrixIn"], {"multiIndices": True}),
            ("getAttr", ["pick.input"], {"multiIndices": True}),
        ],
    ),
]


# `file -exportSelected` and `-exportAll`, with what Maya answers on the file
# they write once it is opened
def exported(names, **flags):
    """Select the names and export them to `part.ma`."""
    asked = {"exportSelected": True, "type": "mayaAscii", "force": True}
    asked.update(flags)
    return [("select", list(names), {"noExpand": True}), ("file", [PART], asked)]


def whole(**flags):
    asked = {"exportAll": True, "type": "mayaAscii", "force": True}
    asked.update(flags)
    return [("file", [PART], asked)]


def of_part(names, *queries):
    """What Maya tells of the file written, and of what drives the nodes."""
    asked = [
        ("ls", [], {"long": True}),
        ("file", [], {"query": True, "reference": True}),
        ("currentUnit", [], {"query": True, "linear": True}),
    ]
    for name in names:
        asked.append(
            (
                "listConnections",
                [name],
                {"connections": True, "plugs": True, "destination": False},
            )
        )
    return (PART, asked + list(queries))


PART = "$PY_MAYA_EXPORTS/part.ma"
KEEP = {"preserveReferences": True}
LEFT = [
    ("ls", [], {"selection": True}),
    ("ls", [], {"long": True}),
    ("file", [], {"query": True, "reference": True}),
    ("fileInfo", ["exportedFrom"], {"query": True}),
]
CASES["rig"] += [
    (
        "export a skinned mesh",
        exported(["|body"]),
        LEFT,
        of_part(
            ["bodySkin", "|body|bodyShape", "|hip", "bindPose1"],
            ("skinCluster", ["bodySkin"], {"query": True, "influence": True}),
            (
                "skinPercent",
                ["bodySkin", "bodyShape.vtx[1]"],
                {"query": True, "value": True},
            ),
            ("getAttr", ["|hip.worldMatrix"], {}),
        ),
    ),
    (
        "export a joint",
        exported(["|hip"], options="v=0;"),
        [],
        of_part(["|hip", "|hip|knee"], ("getAttr", ["|hip|knee.worldMatrix"], {})),
    ),
    (
        "export constrained nodes",
        exported(["|follower", "|aimed"]),
        [],
        of_part(["|follower", "|aimed"], ("getAttr", ["|follower.worldMatrix"], {})),
    ),
    ("export a blend shape", exported(["blobShapes"]), [], of_part(["blobShapes"])),
    ("export an IK handle", exported(["|legIk"]), [], of_part(["|legIk"])),
    ("export the whole rig", whole(), LEFT, of_part(["bodySkin", "|follower"])),
]
CASES["queries"] += [
    (
        "export a keyed node",
        exported(["|timed"]),
        LEFT,
        of_part(
            ["|timed"],
            ("keyframe", ["|timed"], {"query": True, "valueChange": True}),
            ("getAttr", ["|timed.translateX"], {"time": 7}),
        ),
    ),
    (
        "export a set",
        exported(["mixedSet"]),
        [],
        of_part(["mixedSet"], ("sets", ["mixedSet"], {"query": True})),
    ),
    (
        "export a choice",
        exported(["picked"]),
        [],
        of_part(["picked", "kinds", "compounds"]),
    ),
    ("export a shader list", exported(["defaultShaderList1"]), [], of_part([])),
    ("export a component", exported(["|block.f[0]"]), [], of_part([])),
]
CASES["points"] += [
    (
        "export a lattice",
        exported(["|cageLattice"]),
        [],
        of_part(["cage", "|latticed|latticedShape"]),
    ),
    (
        "export a mesh with history",
        exported(["|history"]),
        [],
        of_part(
            ["|history|historyShape"],
            ("polyEvaluate", ["|history"], {"vertex": True}),
            ("pointPosition", ["|history.vtx[2]"], {"world": True}),
        ),
    ),
]
CASES["layers"] += [
    ("export a node in layers", exported(["|box"]), [], of_part(["|box", "layerA"])),
]
CASES["units"] += [
    (
        "export a node in metres",
        exported(["|anim"]),
        [],
        of_part(
            ["|anim"],
            ("getAttr", ["|anim.translate"], {}),
            ("keyframe", ["|anim"], {"query": True, "valueChange": True}),
        ),
    ),
]
CASES["refedits"] += [
    (
        "export the whole scene with its reference",
        loaded("eRN") + whole(**KEEP),
        LEFT,
        of_part([], ("fileInfo", ["exportedFrom"], {"query": True})),
    ),
]
ASKED_IN_A = of_part(
    ["aRN"],
    ("referenceQuery", ["aRN"], {"editStrings": True}),
    ("referenceQuery", ["aRN"], {"namespace": True}),
    ("getAttr", ["lamp.translate"], {}),
)
ASKED_IMPORTED = of_part(
    ["a:ctl", "a:tip", "a:crate", "a:crateShape", "a:paintSG"],
    ("getAttr", ["a:ctl.translate"], {}),
    ("getAttr", ["a:ctl.size"], {}),
    ("getAttr", ["a:tip.worldMatrix"], {}),
    ("sets", ["a:paintSG"], {"query": True}),
    ("keyframe", ["a:crate"], {"query": True, "valueChange": True}),
)
CASES["stage"] += [
    ("export a referenced node", A + exported(["a:ctl"], **KEEP), LEFT, ASKED_IN_A),
    (
        "export a referenced node imported",
        A + exported(["a:ctl"]),
        LEFT,
        ASKED_IMPORTED,
    ),
    (
        "export a reference node",
        A + exported(["aRN"], **KEEP),
        [],
        of_part(["aRN"], ("referenceQuery", ["aRN"], {"editStrings": True})),
    ),
    (
        "export a local node a reference drives",
        A + exported(["|lamp"], **KEEP),
        [],
        ASKED_IN_A,
    ),
    (
        "export both references",
        BOTH + exported(["a:root", "|shelf"], **KEEP),
        LEFT,
        of_part(["aRN", "bRN"], ("listRelatives", ["shelf"], {"allDescendents": True})),
    ),
    ("export the whole stage", BOTH + whole(**KEEP), LEFT, of_part(["aRN", "bRN"])),
    ("export nothing", [("select", [], {"clear": True})] + exported([])[1:], []),
    (
        "export with no type",
        [("select", ["lamp"], {}), ("file", [PART], {"exportSelected": True})],
        [],
    ),
    (
        "export to a missing folder",
        [
            ("select", ["lamp"], {}),
            (
                "file",
                ["$PY_MAYA_EXPORTS/missing/part.ma"],
                {"exportSelected": True, "type": "mayaAscii", "force": True},
            ),
        ],
        [],
    ),
    (
        "export over a file",
        BOTH
        + exported(["floor"], type="mayaBinary")
        + [("file", [PART], {"exportSelected": True, "type": "mayaAscii"})],
        LEFT,
    ),
]


def edits_on(*nodes):
    """The edits Maya tells for references."""
    return [("referenceQuery", [name], {"editStrings": True}) for name in nodes]


def drag(*names):
    """Vertices moved from where they are."""
    return [("move", [1, 0.5, 0] + list(names), {"relative": True})]


def removing(name, **flags):
    return ("referenceEdit", [name], dict(REMOVE_ALL, **flags))


def of_reference(name, **flags):
    return ("file", [], dict(flags, referenceNode=name))


UNDER_A = [
    ("createNode", ["transform"], {"name": "one", "parent": "a:root"}),
    ("createNode", ["transform"], {"name": "two", "parent": "a:tip"}),
    ("createNode", ["transform"], {"name": "three", "parent": "two"}),
    ("parent", ["lamp", "a:ctl"], {"relative": True}),
]
CRATE = "a:crateShape"
CASES["stage"] += [
    (
        "move the first vertices of a referenced mesh",
        A + drag(CRATE + ".vtx[0:2]"),
        edits_on("aRN") + [("pointPosition", [CRATE + ".vtx[1]"], {"local": True})],
    ),
    (
        "move one vertex of a referenced mesh",
        A + drag(CRATE + ".vtx[3]"),
        edits_on("aRN") + [("pointPosition", [CRATE + ".vtx[3]"], {"local": True})],
    ),
    (
        "move two vertices in a row of a referenced mesh",
        A + drag(CRATE + ".vtx[1:2]") + drag(CRATE + ".vtx[2]"),
        edits_on("aRN"),
    ),
    (
        "move vertices apart of a referenced mesh",
        A + drag(CRATE + ".vtx[1]", CRATE + ".vtx[3:4]"),
        edits_on("aRN"),
    ),
    (
        "move a vertex a referenced file moved",
        [referenced("points.ma", "p")] + drag("p:tweakedShape.vtx[1]"),
        edits_on("pRN"),
    ),
    (
        "remove the edits of an unloaded reference with nodes under it",
        A + UNDER_A + unloaded("aRN") + [removing("aRN")],
        STAGED
        + edits_on("aRN")
        + [
            ("getAttr", ["lamp.scale"], {}),
            ("listRelatives", ["two"], {"allDescendents": True, "fullPath": True}),
        ],
    ),
    (
        "remove the parent edits of an unloaded reference",
        [removing("aRN", editCommand="parent")],
        STAGED + edits_on("aRN"),
    ),
    (
        "remove the edits of what a node of the scene is under",
        [removing("|a:root|a:ctl|a:tip")],
        STAGED + edits_on("aRN"),
    ),
    (
        "remove the edits of an unloaded reference and rename what clashes",
        A
        + [("createNode", ["transform"], {"name": "floor", "parent": "a:root"})]
        + unloaded("aRN")
        + [removing("aRN")],
        STAGED,
    ),
    (
        "import a reference with nodes under the one it holds",
        A
        + [
            ("createNode", ["transform"], {"name": "under", "parent": "a:in:refCube"}),
            of_reference("aRN", importReference=True),
        ],
        STAGED + asked_reference("a:inRN"),
    ),
    (
        "duplicate referenced nodes",
        BOTH
        + [
            ("duplicate", ["a:root"], {"name": "fromA"}),
            ("duplicate", ["b:root"], {"name": "fromB"}),
        ],
        [
            ("listRelatives", [name], {"allDescendents": True, "fullPath": True})
            for name in ("fromA", "fromB")
        ]
        + [
            ("getAttr", ["%s|ctl.%s" % (name, plug)], {})
            for name in ("fromA", "fromB")
            for plug in ("translate", "mode", "label", "worldMatrix")
        ]
        + [
            ("polyEvaluate", ["%s|ctl|crate" % name], {"vertex": True})
            for name in ("fromA", "fromB")
        ],
    ),
    (
        "set a referenced plug over its curve",
        A + [set_attr("a:crate.rotateZ", 5), set_attr("a:crate.rotateX", 6)],
        edits_on("aRN"),
    ),
    (
        "set the children of referenced compounds",
        A
        + [
            set_attr("a:crate.translateX", 4),
            set_attr("a:tip.translateY", lock=True),
            set_attr("a:tip.translateX", 4),
            ("connectAttr", ["extra.scaleX", "a:ctl.scaleY"], {}),
            set_attr("a:ctl.scaleZ", 3),
        ],
        edits_on("aRN"),
    ),
    (
        "connect referenced plugs of other units then remove the reference",
        A
        + [
            ("connectAttr", ["a:ctl.rotateX", "floor.scaleX"], {}),
            ("connectAttr", ["shelf.rotateY", "a:crate.translateY"], {}),
            of_reference("aRN", removeReference=True),
        ],
        STAGED
        + [("ls", [], {"type": "unitConversion"}), ("getAttr", ["floor.scaleX"], {})],
    ),
    (
        "load again a reference in a reference",
        A
        + [
            set_attr("a:in:refCube.translateX", 4),
            ("connectAttr", ["a:in:refCube.rotateX", "extra.rotateX"], {}),
        ]
        + loaded("a:inRN"),
        asked_reference("aRN")
        + asked_reference("a:inRN")
        + values("a:in:refCube.translate", "extra.rotate")
        + [joined_to("extra"), joined_to("a:in:refCube")],
    ),
    (
        "edit a reference with nothing under it loaded",
        [("file", [], {"loadReference": "aRN", "loadReferenceDepth": "topOnly"})]
        + [set_attr("a:ctl.size", 5), set_attr("a:tip.visibility", 0)],
        asked_reference("aRN") + asked_reference("a:inRN"),
    ),
]
NESTED = [("file", [], dict(ALL_DEPTHS, loadReference="outerRN"))]
IN_NESTED = [
    ("ls", [], {"references": True}),
    ("ls", [], {"referencedNodes": True}),
] + [
    query
    for name in ("outerRN", "outer:aRN", "outer:bRN", "outer:lateRN", "outer:depsRN")
    for query in asked_reference(name)
]
CASES["refs_nested"] = [
    ("open with nothing loaded", [], [("ls", [], {"references": True})]),
    ("load everything", NESTED, IN_NESTED),
    (
        "load the top file only",
        [("file", [], {"loadReference": "outerRN", "loadReferenceDepth": "topOnly"})],
        IN_NESTED,
    ),
    ("unload a reference of the file", NESTED + unloaded("outer:bRN"), IN_NESTED),
    (
        "load a reference of the file again",
        NESTED + loaded("outer:lateRN"),
        IN_NESTED,
    ),
    (
        "edit nodes two files down",
        NESTED
        + [
            set_attr("outer:a:refCube.translateX", 4),
            set_attr("outer:b:refCubeShape.visibility", 0),
            ("connectAttr", ["outer:b:refCube.rotateX", "nestGrp.rotateX"], {}),
            ("createNode", ["transform"], {"name": "low", "parent": "outer:b:refCube"}),
            ("addAttr", ["outer:late:refCube"], {"longName": "note"}),
        ],
        IN_NESTED
        + [joined_to("nestGrp"), ("listRelatives", ["low"], {"parent": True})],
    ),
    (
        "edit nodes two files down then unload",
        NESTED
        + [
            set_attr("outer:a:refCube.translateX", 4),
            ("createNode", ["transform"], {"name": "low", "parent": "outer:b:refCube"}),
        ]
        + unloaded("outerRN"),
        [("ls", [], {"dagObjects": True, "long": True})] + asked_reference("outerRN"),
    ),
    (
        "import the top file",
        NESTED + [of_reference("outerRN", importReference=True)],
        [("ls", [], {"references": True})]
        + asked_reference("outer:aRN")
        + asked_reference("outer:bRN"),
    ),
]


def record(calls, command, args, flags):
    """Call the command and keep its answer."""
    call = {"command": command, "args": list(args), "flags": flags}
    try:
        call["result"] = getattr(cmds, command)(*args, **flags)
    except (RuntimeError, ValueError, TypeError) as error:
        call["error"] = [type(error).__name__, ("%s" % error).strip()]
    calls.append(call)


# Names of components and plugs, what a selection makes of them, and pivots
CHOSEN = [
    ("ls", [], {"selection": True}),
    ("ls", [], {"selection": True, "flatten": True}),
    ("ls", [], {"orderedSelection": True}),
]


def listed(*names):
    found = []
    for name in names:
        found += [
            ("ls", [name], {}),
            ("ls", [name], {"flatten": True}),
            ("ls", [name], {"long": True}),
            ("objExists", [name], {}),
        ]
    return found


def expanded(name, mask):
    return [
        ("filterExpand", [name], {"selectionMask": mask}),
        ("filterExpand", [name], {"selectionMask": mask, "expand": False}),
    ]


def pivots_of(name):
    found = []
    for pivot in ("rotatePivot", "scalePivot", "rp", "sp"):
        plug = name + "." + pivot
        found.append(("xform", [plug], {"query": True, "translation": True}))
        flags = {"query": True, "translation": True, "worldSpace": True}
        found.append(("xform", [plug], flags))
    for plug in ("rotatePivot", "scalePivot", "rotatePivotTranslate"):
        found.append(("getAttr", [name + "." + plug], {}))
    return found


CASES["points"] += [
    (
        "names of components",
        [],
        listed(
            "plainCube.vtx[*]",
            "plainCubeShape.vtx[2:3]",
            "plainCube.vtx[7:99]",
            "plainCube.vtx[99]",
            "plainCube.pt[1]",
            "plainCube.pnts[1:2]",
            "plainCube.cp[*]",
            "plainCube.f[*]",
            "plainCube.e[1]",
            "plainCube.map[0:3]",
            "plainCube.cv[0]",
            "wavy.cv[*]",
            "wavy.cp[1]",
            "wavy.ep[*]",
            "sheet.cv[*]",
            "sheet.cv[*][*]",
            "sheet.cv[5]",
            "sheet.cv[2:7]",
            "sheet.cv[1][*]",
            "sheet.cv[0:1][1:2]",
            "sheet.cp[5]",
            "cageLattice.pt[*]",
            "cageLattice.pt[1]",
            "cageLattice.pt[1][1][1]",
            "cageLattice.pt[0][*][*]",
            "inA.vtx[1]",
            "nothing.vtx[1]",
        )
        + expanded("plainCube.vtx[2:3]", 31)
        + expanded("plainCube.f[*]", 34)
        + expanded("sheet.cv[2:7]", 28)
        + expanded("cageLattice.pt[1]", 46),
    ),
    (
        "names of plugs",
        [],
        listed(
            "plainCube.tx",
            "plainCube.t",
            "plainCube.i",
            "plainCube.wm[0]",
            "plainCube.instObjGroups[0]",
            "plainCubeShape.pnts[0].pntx",
            "plainCube.nothing",
        ),
    ),
    (
        "boxes of components",
        [],
        [
            ("exactWorldBoundingBox", ["plainCube.vtx[0:1]"], {}),
            ("exactWorldBoundingBox", ["plainCube.f[1]"], {}),
            ("exactWorldBoundingBox", ["sheet.cv[2:7]"], {}),
            ("exactWorldBoundingBox", ["cageLattice.pt[1]"], {}),
            ("exactWorldBoundingBox", ["plainCube.e[0]", "tweaked.vtx[1]"], {}),
        ],
    ),
    (
        "select components by several names",
        [select("plainCubeShape.vtx[5]", "plainCube.vtx[0:1]", "plainCube.f[2]")],
        CHOSEN,
    ),
    (
        "select components of two meshes in turn",
        [select("plainCube.f[2]", "tweaked.f[1]", "plainCube.f[0:1]")],
        CHOSEN,
    ),
    (
        "add components of a mesh selected before another",
        [
            select("plainCube.f[2]", "tweaked.f[1]"),
            select("plainCube.f[0:1]", "plainCube.f[2]", add=True),
        ],
        CHOSEN,
    ),
    (
        "toggle components",
        [
            select("plainCube.vtx[0:3]"),
            select("plainCube.vtx[2:5]", toggle=True),
        ],
        CHOSEN,
    ),
    (
        "deselect components",
        [
            select("plainCube.vtx[0:3]", "tweaked"),
            select("plainCube.vtx[1]", "tweaked", deselect=True),
        ],
        CHOSEN,
    ),
    (
        "select points of a surface out of order",
        [select("sheet.cv[2][2]", "sheet.cv[0:1][1:2]", "sheet.cv[0][0]")],
        CHOSEN,
    ),
    (
        "select points of a lattice out of order",
        [select("cageLattice.pt[1][1][0:1]", "cageLattice.pt[0][0][0]")],
        CHOSEN,
    ),
    (
        "select plugs",
        [select("plainCube.tx", "plainCube.wm[0]", "plainCube")],
        CHOSEN,
    ),
    (
        "select a node again with what is under it",
        [
            select("plainCubeShape", "wavy"),
            select("plainCube", add=True, hierarchy=True),
        ],
        CHOSEN,
    ),
    (
        "count the components selected",
        [select("plainCube.vtx[0:3]", "plainCube.f[1]", "tweaked.vtx[2]")],
        [
            ("polyEvaluate", [], {"vertexComponent": True}),
            ("polyEvaluate", [], {"faceComponent": True}),
            ("polyEvaluate", ["plainCube"], {"vertexComponent": True}),
        ],
    ),
    (
        "name components that are not there",
        [
            select("plainCube.vtx[99]"),
            select("plainCube.cv[0]"),
            select("plainCube.nothing"),
            select("plainCube.vtx["),
        ],
        CHOSEN,
    ),
    ("places of pivots", [], pivots_of("plainCube") + pivots_of("inA")),
    (
        "move pivots by name",
        [
            ("move", [1, 2, 3, "plainCube.rotatePivot"], {}),
            ("move", [4, 5, 6, "inB.scalePivot", "inB.rotatePivot"], {}),
            ("move", [1, 0, 0, "solo.rp"], {"relative": True}),
        ],
        pivots_of("plainCube") + pivots_of("inB"),
    ),
    (
        "move pivots by name to a place in the world",
        [
            (
                "move",
                [1, 2, 3, "plainCube.rp", "plainCube.sp"],
                {"absolute": True, "worldSpace": True},
            ),
            (
                "move",
                [1, 2, 3, "inB.sp", "inB.rp"],
                {"relative": True, "worldSpace": True},
            ),
        ],
        pivots_of("plainCube") + pivots_of("inB"),
    ),
]

CASES["points"] += [
    (
        "add a parent to a node of the world",
        [parent("plainCube", "hidden", addObject=True)],
        instanced("plainCube", "hidden"),
    ),
    (
        "add a parent to nodes of the world and of a group",
        [parent("plainCube", "inA", "hidden", addObject=True)],
        instanced("plainCube", "inA", "hidden"),
    ),
    (
        "add a parent then edit the instance",
        [
            parent("wavy", "hidden", addObject=True),
            ("setAttr", ["|hidden|wavy.translateX", 4], {}),
        ],
        instanced("wavy") + [("getAttr", ["|wavy.translate"], {})],
    ),
    (
        "names of components of an intermediate shape",
        [select("latticedShapeOrig.vtx[0:1]", "latticed.f[0]")],
        CHOSEN
        + listed("latticedShapeOrig.vtx[*]", "*Orig.vtx[0]", "latticed*.f[1]")
        + [("polyEvaluate", ["latticedShapeOrig.vtx[0]"], {"vertex": True})],
    ),
    (
        "move points a pattern finds",
        [("move", [0, 1, 0, "plain*.vtx[1]"], {"relative": True})],
        [("pointPosition", ["plainCube.vtx[1]"], {})],
    ),
]

# What names components when a mesh has company, and what a selection keeps
BESIDE = [
    ("createNode", ["transform"], {"name": "extra", "parent": "plainCube"}),
]
CONVERSIONS = ("toVertex", "toEdge", "toFace", "toUV", "toVertexFace")


def converted(*names):
    """Every conversion of components, with what they hold whole or not."""
    found = []
    for target in CONVERSIONS:
        for more in ({}, {"internal": True}, {"border": True}):
            found.append(
                (
                    "polyListComponentConversion",
                    list(names),
                    dict(more, **{target: True}),
                )
            )
    return found


def with_attr(node, name, kind, **flags):
    flags.update(longName=name, attributeType=kind, keyable=True)
    return ("addAttr", [node], flags)


def keyed_twice(plug, first, last):
    return [
        ("setKeyframe", [plug], {"time": 1, "value": first}),
        ("setKeyframe", [plug], {"time": 6, "value": last}),
    ]


def counted(name):
    flags = ("vertex", "edge", "face", "uvcoord", "triangle", "shell", "uvShell")
    flags += ("boundingBox", "boundingBox2d", "area", "worldArea")
    return [("polyEvaluate", [name], {flag: True}) for flag in flags]


def hiding(name, *chosen):
    return (
        "hide %s with %s selected" % (name, " and ".join(chosen)),
        BESIDE + [select(*chosen), ("hide", [name], {})],
        CHOSEN,
    )


CASES["points"] += [
    (
        "name the components of a mesh with a node beside it",
        BESIDE + [select("plainCube.vtx[0:1]", "plainCubeShape.f[2]")],
        CHOSEN
        + listed("plainCube.vtx[0:1]", "plainCubeShape.vtx[0:1]")
        + expanded("plainCube.vtx[0:1]", 31)
        + expanded("plainCube", 12)
        + [
            (
                "polyListComponentConversion",
                ["plainCube.f[0]"],
                {"toVertex": True},
            ),
            ("listRelatives", [], {"parent": True}),
        ],
    ),
    (
        "name the points of a curve with a node beside it",
        [("createNode", ["transform"], {"name": "extra", "parent": "wavy"})],
        listed("wavy.cv[0:1]", "wavyShape.cv[1]"),
    ),
    (
        "select components then put a node beside the mesh",
        [
            select("plainCube.vtx[0:1]"),
            (
                "createNode",
                ["transform"],
                {"name": "extra", "parent": "plainCube", "skipSelect": True},
            ),
        ],
        CHOSEN,
    ),
    (
        "hilite a node with its plug and components selected",
        [
            select("plainCube.vtx[0:1]", "plainCube.translateX", "plainCube"),
            ("hilite", ["plainCube"], {}),
        ],
        CHOSEN,
    ),
    hiding("plainCube", "plainCube.translateX"),
    hiding("plainCube", "plainCube.translateX", "plainCube", "plainCube.vtx[0:1]"),
    hiding("plainCube", "extra.translateX", "extra", "plainCube.vtx[0:1]"),
    hiding("plainCubeShape", "plainCube.translateX", "plainCube", "plainCube.f[0]"),
    hiding("extra", "plainCube.vtx[0]", "extra.translateX", "extra"),
    (
        "hide plugs and components",
        [
            ("hide", ["plainCube.translateX", "inA.vtx[0]", "inB"], {}),
            select("plainCube.translateX", "wavy"),
            ("hide", [], {}),
            ("showHidden", ["inB.translateX"], {}),
        ],
        CHOSEN
        + [
            ("getAttr", [name + ".visibility"], {})
            for name in ("plainCube", "inA", "inB", "wavy")
        ],
    ),
    (
        "group components and plugs selected",
        [select("plainCube.vtx[0]", "plainCube.translateX"), ("group", [], {})],
        CHOSEN + instanced("plainCube"),
    ),
    (
        "group a node selected with components",
        [select("plainCube.vtx[0]", "inA"), ("group", [], {})],
        CHOSEN + instanced("inA"),
    ),
    (
        "read a mesh with nothing in it",
        [("createNode", ["mesh"], {"name": "hollowShape"})],
        counted("hollowShape")
        + [
            ("polyEvaluate", ["hollowShape"], {}),
            ("exactWorldBoundingBox", ["hollowShape"], {}),
            ("objectCenter", ["hollowShape"], {}),
            ("ls", ["hollowShape.vtx[0]"], {}),
            ("ls", ["hollowShape.f[*]"], {}),
            ("filterExpand", ["hollowShape.vtx[0]"], {"selectionMask": 31}),
            ("pointPosition", ["hollowShape.vtx[0]"], {}),
            ("polyUVSet", ["hollowShape"], {"query": True, "allUVSets": True}),
            ("polyUVSet", ["hollowShape"], {"query": True, "allUVSetsIndices": True}),
        ],
    ),
    (
        "cut a mesh from the node that makes it",
        [("disconnectAttr", ["polyCube1.output", "historyShape.inMesh"], {})],
        counted("history") + [("pointPosition", ["history.vtx[1]"], {})],
    ),
    (
        "count a mesh with no flag",
        [],
        [
            ("polyEvaluate", ["plainCube"], {}),
            ("polyEvaluate", [], {}),
            ("polyEvaluate", ["tweaked"], {}),
        ],
    ),
    (
        "convert the components of a cube",
        [],
        converted("plainCube.vtx[0:3]")
        + converted("plainCube.vtx[5]")
        + converted("plainCube.e[0]", "plainCube.e[4]", "plainCube.e[10]")
        + converted("plainCube.f[0:2]")
        + converted("plainCube.map[2:5]")
        + converted("plainCube.map[8:9]")
        + converted("plainCube.f[0]", "plainCube.vtx[6]")
        + converted("plainCube.vtx[6]", "plainCube.f[0]"),
    ),
    (
        "convert whole meshes",
        [],
        converted("plainCube", "plainCubeShape", "inA.f[1]")
        + converted("wavy", "plainCube.translateX")
        + [
            (
                "polyListComponentConversion",
                ["plainCube.f[0]", "plainCube.vtx[6]", "plainCube.e[8]"],
                {flag: True, "toVertex": True},
            )
            for flag in (
                "fromVertex",
                "fromEdge",
                "fromFace",
                "fromUV",
                "fromVertexFace",
            )
        ]
        + [
            (
                "polyListComponentConversion",
                ["plainCube.f[0]"],
                {"toVertex": True, "internal": True, "border": True},
            ),
            ("polyListComponentConversion", ["missing"], {"toVertex": True}),
        ],
    ),
    (
        "bake curves on plugs that round and bound",
        [
            with_attr("inA", "near", "double", minValue=0, maxValue=1),
            with_attr("inA", "count", "long"),
        ]
        + keyed_twice("inA.near", 4, -3.7)
        + keyed_twice("inA.count", 0.4, 3.7)
        + keyed_twice("inA.visibility", 2, -1)
        + [
            (
                "bakeResults",
                ["inA.near", "inA.count", "inA.visibility"],
                {"simulation": False, "time": (1, 6)},
            ),
        ],
        [
            ("keyframe", [plug], {"query": True, "valueChange": True})
            for plug in ("inA.near", "inA.count", "inA.visibility")
        ],
    ),
]


def tried(name, *calls):
    """Edits of a referenced node, and what Maya notes of them."""
    return (name, A + list(calls), edits_on("aRN") + drawn_at("a:crate", "a:ctl"))


def drawn_at(*names):
    return [
        ("getAttr", [name + "." + plug], {})
        for name in names
        for plug in ("translate", "rotate", "scale", "worldMatrix")
    ]


CASES["stage"] += [
    tried("scale a referenced node by one", ("scale", [1, 1, 1, "a:crate"], {})),
    tried("scale one axis", ("scale", [1, 3, 1, "a:crate"], {})),
    tried(
        "turn a referenced node by nothing",
        ("rotate", [0, 0, 0, "a:crate"], {"relative": True}),
    ),
    tried(
        "set the scale and pivots a referenced node has",
        ("xform", ["a:crate"], {"scale": [1, 1, 1]}),
        ("xform", ["a:crate"], {"pivots": [0, 0, 0]}),
        ("xform", ["a:crate"], {"rotateOrder": "xyz"}),
    ),
    tried(
        "set the numbers a referenced node has",
        set_attr("a:crate.scaleY", 1),
        set_attr("a:crate.scale", 1, 1, 1),
    ),
    tried(
        "scale a keyed referenced node to its values",
        ("setKeyframe", ["a:ctl.scaleX"], {"time": 1, "value": 2}),
        ("scale", [2, 1, 1, "a:ctl"], {}),
    ),
    tried(
        "scale a keyed referenced node",
        ("setKeyframe", ["a:ctl.scaleX"], {"time": 1, "value": 2}),
        ("scale", [2, 1, 1.5, "a:ctl"], {}),
    ),
    tried(
        "show referenced nodes that show",
        ("showHidden", ["a:crate"], {"above": True}),
        ("hide", ["a:tip"], {}),
        ("hide", ["a:tip"], {}),
    ),
    (
        "parent a referenced node to the one it is under",
        A + [parent("a:ctl", "a:root")],
        edits_on("aRN"),
    ),
    (
        "instance a node with a referenced node under it",
        A + [parent("a:ctl", "lamp"), ("instance", ["lamp"], {"name": "copy"})],
        [("ls", ["lamp", "copy"], {"dagObjects": True, "long": True})]
        + [("listRelatives", ["a:ctl"], {"allParents": True, "fullPath": True})]
        + edits_on("aRN"),
    ),
]
CASES["refedits"] += [
    (
        "instance a node a reference drove",
        loaded("eRN")
        + [("select", ["localLoc"], {})]
        + unloaded("eRN")
        + [("instance", ["localLoc"], {"name": "copy"})],
        [
            ("getAttr", ["copy.translate"], {}),
            ("getAttr", ["localLoc.translate"], {}),
            ("ls", [], {"dagObjects": True, "long": True}),
        ],
    ),
]
CASES["refs_nested"] += [
    (
        "unload a reference that drives a node",
        NESTED + unloaded("outer:bRN"),
        [("getAttr", ["nestLoc.scale"], {}), joined_to("nestLoc")]
        + asked_reference("outerRN"),
    ),
    (
        "put nodes under several nested references",
        NESTED
        + [
            ("createNode", ["transform"], {"name": "one", "parent": "outer:a:refCube"}),
            ("createNode", ["transform"], {"name": "two", "parent": "outer:b:refCube"}),
            parent("two", "one"),
            ("connectAttr", ["outer:b:refCube.rotateX", "two.rotateX"], {}),
            ("connectAttr", ["outer:late:refCube.rotateX", "one.rotateX"], {}),
        ],
        [
            query
            for name in ("outerRN", "outer:aRN", "outer:bRN", "outer:lateRN")
            for query in edits_on(name)
        ]
        + [("listRelatives", ["one"], {})],
    ),
]


def set_down(name, translate, rotate):
    return [
        ("createNode", ["transform"], {"name": name}),
        set_attr(name + ".translate", *translate),
        set_attr(name + ".rotate", *rotate),
    ]


# Two targets that turn the held node exactly opposite ways
OPPOSITE = (
    set_down("held", (1.75, -1.35, -4), (45, 142, 163))
    + set_down("first", (-4, -3, -3), (47, -120, 152))
    + set_down("second", (-1.9, -3.2, -3), (-110, 56, 99))
    + [
        ("parentConstraint", [target, "held"], {"maintainOffset": True})
        for target in ("first", "second")
    ]
)
HELD = [("getAttr", ["held." + plug], {}) for plug in ("translate", "rotate")]
BOXED = cubes("crate")

CASES["names"] += [
    ("constrain to targets that turn opposite ways", OPPOSITE, HELD),
    (
        "turn one of two opposite targets a little",
        OPPOSITE + [set_attr("second.rotateX", -109)],
        HELD,
    ),
]
CASES["queries"] += [
    (
        "select components of an intermediate shape",
        BOXED
        + [
            set_attr("crateShape.intermediateObject", True),
            ("select", ["crateShape.vtx[0]"], {}),
        ],
        [
            ("ls", [], {"selection": True}),
            ("ls", [], {"selection": True, "long": True}),
            ("ls", ["crateShape.vtx[0:1]"], {}),
            ("ls", ["crate.vtx[0:1]"], {}),
            ("filterExpand", ["crateShape.vtx[0]"], {"selectionMask": 31}),
        ],
    ),
    (
        "connect the points of shapes",
        BOXED
        + [
            (
                "curve",
                [],
                {
                    "name": "wire",
                    "degree": 1,
                    "point": [(0, 0, 0), (1, 0, 0), (2, 0, 0)],
                },
            ),
            ("connectAttr", ["cubes.translate", "crateShape.pnts[2]"], {}),
            ("connectAttr", ["cubes.translate", "wire.controlPoints[0]"], {}),
        ],
        [
            ("listConnections", [word], flags)
            for word in (
                "wire.controlPoints[0]",
                "wire.cv[0]",
                "wire.cv[1]",
                "wire.controlPoints[1]",
                "crateShape.pnts[2]",
                "crate.pt[2]",
                "crate.vtx[2]",
                "crate.vtx[3]",
                "crate.f[0]",
                "crate.f[2]",
            )
            for flags in ({}, {"plugs": True, "connections": True})
        ],
    ),
    (
        "expand whole objects",
        BOXED,
        [
            ("filterExpand", [word], {"selectionMask": 12, "fullPath": full})
            for word in ("crate", "crateShape")
            for full in (True, False)
        ],
    ),
    (
        "duplicate a node named twice",
        BOXED
        + [("select", ["crate"], {}), ("duplicate", [["crate", "crateShape"]], {})],
        [("ls", [], {"selection": True}), ("ls", ["crate*"], {})],
    ),
    (
        "duplicate a node named twice as roots",
        BOXED
        + [
            ("group", ["crate"], {"name": "box"}),
            (
                "duplicate",
                [["crate", "box", "crateShape"]],
                {"returnRootsOnly": True},
            ),
        ],
        [("ls", ["box*"], {"dagObjects": True, "long": True})],
    ),
    (
        "duplicate a default node",
        [("duplicate", ["lambert1"], {}), ("duplicate", ["time1", "cubes"], {})],
        [("ls", [], {"materials": True}), ("ls", ["cubes*"], {})],
    ),
    (
        "force faces and then their object into a shading group",
        BOXED
        + [
            shading_group("firstSG"),
            ("sets", ["crate.f[2]", "crate"], {"forceElement": "firstSG"}),
        ],
        [("sets", ["firstSG"], {"query": True})],
    ),
    (
        "force an object and then its faces into a shading group",
        BOXED
        + [
            shading_group("firstSG"),
            ("sets", ["crate", "crate.f[2]"], {"forceElement": "firstSG"}),
        ],
        [("sets", ["firstSG"], {"query": True})],
    ),
]
CASES["instances"] += [
    (
        "select components of the first instance",
        [("select", ["hero.vtx[0:1]"], {})],
        [
            ("ls", [], {"selection": True}),
            ("ls", [], {"selection": True, "long": True}),
        ],
    ),
    (
        "select components of a second instance",
        [("select", ["heroInstance.vtx[0]"], {})],
        [("ls", [], {"selection": True})],
    ),
]
CASES["stage"] += [
    (
        "add a parent to a referenced node",
        A + loaded("bRN") + [parent("a:crate", "b:ctl", addObject=True)],
        [("listRelatives", ["a:crate"], {"allParents": True, "fullPath": True})],
    ),
    (
        "disconnect the creator of a referenced shape",
        loaded("bRN")
        + [
            ("polyCube", [], {"name": "made"}),
            (
                "connectAttr",
                ["polyCube1.output", "b:in:refCubeShape.inMesh"],
                {"force": True},
            ),
            ("disconnectAttr", ["polyCube1.output", "b:in:refCubeShape.inMesh"], {}),
        ],
        edits_on("bRN") + [joined_to("b:in:refCubeShape")],
    ),
]
CASES["refs_nested"] += [
    (
        "keep a namespace while its reference loads again",
        [
            ("file", [], {"loadReference": "outerRN"}),
            ("file", [], {"loadReference": "outerRN", "loadReferenceDepth": "topOnly"}),
        ],
        [
            ("namespaceInfo", ["outer"], {"listOnlyNamespaces": True, "recurse": True}),
            ("namespace", [], {"exists": "outer:deps:child"}),
        ],
    ),
    (
        "move a node from one nested reference to another",
        NESTED
        + [
            ("createNode", ["transform"], {"name": "one", "parent": "outer:a:refCube"}),
            parent("one", "outer:b:refCube"),
        ],
        edits_on("outerRN")
        + [("listRelatives", ["one"], {"fullPath": True, "parent": True})],
    ),
]

CASES["queries"] += [
    (
        "count components of meshes selected again",
        cubes("crate", "chest")
        + [("select", ["chest.f[0:5]", "crate.vtx[4:7]", "crate"], {})],
        [
            ("polyEvaluate", args, flags)
            for args in ([], ["crate"])
            for flags in (
                {"faceComponent": True},
                {"vertexComponent": True},
                {"faceComponent": True, "vertexComponent": True},
                {"vertex": True, "faceComponent": True},
                {"vertex": True, "face": True},
            )
        ],
    ),
    (
        "count components with nothing selected",
        [("select", [], {"clear": True})],
        [("polyEvaluate", [], {"faceComponent": True, "vertexComponent": True})],
    ),
]

CASES["queries"] += [
    (
        "remove an object whose faces came from two shading groups",
        cubes("crate")
        + [
            (
                "sets",
                [],
                {
                    "empty": True,
                    "renderable": True,
                    "noSurfaceShader": True,
                    "name": "steel",
                },
            ),
            (
                "sets",
                [],
                {
                    "empty": True,
                    "renderable": True,
                    "noSurfaceShader": True,
                    "name": "brass",
                },
            ),
            ("sets", ["crate.f[5]"], {"forceElement": "brass"}),
            ("sets", ["crate.f[4:5]"], {"forceElement": "steel"}),
            ("sets", ["crate"], {"remove": "steel"}),
        ],
        [
            ("sets", ["steel"], {"query": True}),
            ("sets", ["brass"], {"query": True}),
            ("ls", [], {"type": "groupId"}),
        ],
    ),
    (
        "add a proxy of a plug of a missing node",
        cubes("crate")
        + [
            ("addAttr", ["crate"], {"longName": "mirror", "proxy": "noSuchNode.scaleY"})
        ],
        [("listAttr", ["crate"], {"userDefined": True})],
    ),
]


def answers(queries):
    calls = []
    for command, args, flags in queries:
        record(calls, command, args, flags)
    return calls


def new_scene():
    """A new scene with the plugins Maya started with."""
    cmds.file(new=True, force=True)
    for plugin in cmds.pluginInfo(query=True, listPlugins=True) or []:
        if plugin not in STARTUP_PLUGINS:
            cmds.unloadPlugin(plugin, force=True)


def statements(nodes):
    """The `addAttr` statements Maya writes for the nodes, by node, from a
    `.ma` saved aside. Nodes the scene lacks are left out."""
    target = os.path.join(cmds.internalVar(userTmpDir=True), "dump_edits.ma")
    cmds.file(rename=target)
    cmds.file(save=True, type="mayaAscii", force=True)
    with io.open(target, encoding="latin-1") as handle:
        text = handle.read()
    os.remove(target)
    found = {}
    current = None
    for statement in text.split(";\n"):
        words = statement.split()
        if words[:1] in (["createNode"], ["select"]):
            name = words[-1].lstrip(":")
            if words[0] == "createNode":
                name = statement.split('-n "')[1].split('"')[0]
            current = name if name in nodes else None
            if current is not None:
                found[current] = []
        elif words[:1] == ["addAttr"] and current is not None:
            found[current].append(" ".join(words))
    return found


def run(path, case):
    """One case on one scene file, as what it called and what Maya answered."""
    name, edits, queries = case[:3]
    folder = os.path.dirname(os.path.abspath(path)).replace("\\", "/")
    os.environ["PY_MAYA_SAMPLES"] = folder
    new_scene()
    cmds.file(path, open=True, force=True, loadReferenceDepth="none")
    found = {"name": name, "edits": answers(edits), "queries": answers(queries)}
    nodes = set()
    for command, args, _ in edits:
        if command in ("addAttr", "deleteAttr"):
            for word in args:
                nodes.add(word.partition(".")[0])
    if nodes:
        found["statements"] = statements(nodes)
    if len(case) > 3:
        written, asked = case[3]
        new_scene()
        cmds.file(written, open=True, force=True, loadReferenceDepth="none")
        found["exported"] = {"file": written, "queries": answers(asked)}
    text = json.dumps(found, sort_keys=True, default=repr)
    text = text.replace(folder, "$PY_MAYA_SAMPLES")
    text = text.replace(EXPORTS, "$PY_MAYA_EXPORTS")
    if "/Users/" in text:
        raise RuntimeError("a home folder in the answers of " + path)
    return json.loads(text)


def write(scene, cases):
    """One line per case, the cases the formats answer differently by format."""
    lines = []
    for by_format in cases:
        formats = sorted(by_format)
        case = by_format[formats[0]]
        if any(by_format[extension] != case for extension in formats):
            case = {"name": case["name"], "formats": by_format}
        lines.append(json.dumps(case, sort_keys=True))
    text = "[\n" + ",\n".join(lines) + "\n]\n"
    # ASCII JSON in binary mode: the same bytes from Python 2.7 (Maya 2018) and 3
    with io.open(scene + ".edits.json", "wb") as f:
        f.write(text.encode("ascii"))
    print("wrote", scene + ".edits.json", len(lines), "cases")


STARTUP_PLUGINS = set(cmds.pluginInfo(query=True, listPlugins=True) or [])
samples = os.path.abspath(sys.argv[1])
# Scene names after the folder limit the cases to those scenes
wanted = set(sys.argv[2:])
for scene in sorted(CASES):
    if wanted and scene not in wanted:
        continue
    cases = []
    for case in CASES[scene]:
        by_format = {}
        for extension in ("ma", "mb"):
            path = os.path.join(samples, scene + "." + extension)
            by_format[extension] = run(path, case)
        cases.append(by_format)
    write(os.path.join(samples, scene), cases)
shutil.rmtree(EXPORTS)
maya.standalone.uninitialize()
