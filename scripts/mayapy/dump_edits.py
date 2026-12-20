# -*- coding: utf-8 -*-
"""Record what Maya does with edit commands on scenes (`<scene>.edits.json`).

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_edits.py samples/models/maya2025

A case opens a scene with its references not loaded, runs edit commands,
then asks query commands. One case per line, with every command, its
arguments, its flags by long name and what Maya returned or raised. The
`.mb` and `.ma` files of a scene share one file, a case the formats answer
differently is under `formats`. Runs under Python 2.7 (Maya 2018).
"""

from __future__ import print_function, unicode_literals

import io
import json
import os
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.cmds as cmds  # noqa: E402

os.environ.setdefault("PY_MAYA_SAMPLES", "")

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


def record(calls, command, args, flags):
    """Call the command and keep its answer."""
    call = {"command": command, "args": list(args), "flags": flags}
    try:
        call["result"] = getattr(cmds, command)(*args, **flags)
    except (RuntimeError, ValueError, TypeError) as error:
        call["error"] = [type(error).__name__, ("%s" % error).strip()]
    calls.append(call)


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
    name, edits, queries = case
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
    text = json.dumps(found, sort_keys=True, default=repr)
    text = text.replace(folder, "$PY_MAYA_SAMPLES")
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
maya.standalone.uninitialize()
