# -*- coding: utf-8 -*-
"""Build the Maya-made fixtures in samples/models/maya<version>/.

Runs under any mayapy (Python 2.7 for Maya 2018, so no f-strings):

    "C:/Program Files/Autodesk/Maya2024/bin/mayapy.exe" scripts/mayapy/make_fixtures.py

Each scene is saved as both .mb and .ma so every binary chunk has a text twin.
References use `$PY_MAYA_SAMPLES`, but Maya also stores their resolved path:
run the script through a neutral path (`mklink /J C:\\py-maya-scene <this
repository>`, then `mayapy C:/py-maya-scene/scripts/mayapy/make_fixtures.py`).
The run stops if a saved file holds the home folder. Scene names given as
arguments limit the files written to those scenes (`... make_fixtures.py units`).
"""

from __future__ import print_function, unicode_literals

import io
import os
import random
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.api.OpenMaya as om  # noqa: E402
import maya.cmds as cmds  # noqa: E402
import maya.mel as mel  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VERSION = cmds.about(version=True).split()[0]
OUT = os.path.join(ROOT, "samples", "models", "maya" + VERSION)
if not os.path.isdir(OUT):
    os.makedirs(OUT)
os.environ["PY_MAYA_SAMPLES"] = OUT.replace("\\", "/")
HOME = os.path.expanduser("~").replace("\\", "/").lower().encode("utf-8")
LOG_DIR = os.path.join(ROOT, "build")
if not os.path.isdir(LOG_DIR):
    os.makedirs(LOG_DIR)
log = io.open(
    os.path.join(LOG_DIR, "make_fixtures_%s.log" % VERSION), "w", encoding="utf-8"
)
ONLY = set(sys.argv[1:])


def save(name):
    if ONLY and name not in ONLY:
        return
    for ext, kind in ((".mb", "mayaBinary"), (".ma", "mayaAscii")):
        path = os.path.join(OUT, name + ext)
        cmds.file(rename=path)
        cmds.file(save=True, type=kind, force=True)
        with io.open(path, "rb") as f:
            if HOME in f.read().lower():
                raise RuntimeError(
                    "%s names the home folder, run from a neutral path" % path
                )
        log.write("saved %s\n" % path)


def set_path(node, attr, value):
    cmds.setAttr(node + "." + attr, value, type="string")


# ref_child: the file the other scenes reference
cmds.file(new=True, force=True)
cmds.polyCube(name="refCube")
cmds.addAttr("refCube", longName="extra", attributeType="double")
save("ref_child")

# deps: one node per kind of external dependency
cmds.file(new=True, force=True)
cmds.polySphere(name="mySphere")
cmds.setKeyframe("mySphere", attribute="translateX", time=1, value=0)
cmds.setKeyframe("mySphere", attribute="translateX", time=24, value=10)
set_path(
    cmds.shadingNode("file", asTexture=True, name="diffuseTex"),
    "fileTextureName",
    "P:/projects/demo/textures/diffuse.<UDIM>.exr",
)
set_path(
    cmds.shadingNode("file", asTexture=True, name="unicodeTex"),
    "fileTextureName",
    "P:/projets/d\u00e9mo/textures/\u00e9toile.png",
)
set_path(
    cmds.shadingNode("file", asTexture=True, name="longTex"),
    "fileTextureName",
    "P:/" + "x" * 300 + ".tif",
)
# Added attributes with short names, one flagged as a file name
added = cmds.createNode("transform", name="addedAttrs")
cmds.addAttr(
    added,
    longName="sidecarPath",
    shortName="scp",
    dataType="string",
    usedAsFilename=True,
)
set_path(added, "sidecarPath", "P:/data/sidecar.json")
cmds.addAttr(added, longName="offset", shortName="ofs", attributeType="double3")
for axis in "XYZ":
    cmds.addAttr(
        added,
        longName="offset" + axis,
        shortName="ofs" + axis,
        attributeType="double",
        parent="offset",
    )
cmds.setAttr(added + ".offset", 1, 2, 3)
for long_name, short_name, attribute_type, child_type, values in [
    ("uvShift", "aduv", "float2", "float", (0.5, 0.25)),
    ("span", "adsp", "double2", "double", (1.5, 2.5)),
    ("cells", "adce", "long2", "long", (4, 5)),
    ("tile", "adti", "short2", "short", (6, -7)),
    ("voxel", "advo", "short3", "short", (1, 2, 3)),
    ("quat", "adqu", "double4", "double", (0, 0, 0.5, 1)),
]:
    cmds.addAttr(
        added, longName=long_name, shortName=short_name, attributeType=attribute_type
    )
    for axis in "XYZW"[: len(values)]:
        cmds.addAttr(
            added,
            longName=long_name + axis,
            shortName=short_name + axis,
            attributeType=child_type,
            parent=long_name,
        )
    cmds.setAttr(added + "." + long_name, *values)
cmds.file("$PY_MAYA_SAMPLES/ref_child.mb", reference=True, namespace="child")
set_path(cmds.createNode("audio", name="myAudio"), "filename", "P:/sound/dialog.wav")
for plugin, node_type, attr, value in [
    ("gpuCache", "gpuCache", "cacheFileName", "P:/cache/anim_gpu.abc"),
    ("AbcImport", "AlembicNode", "abc_File", "P:/cache/anim.abc"),
    ("mtoa", "aiStandIn", "dso", "P:/cache/standin.ass"),
    ("mtoa", "aiImage", "filename", "P:/textures/ai_image.tx"),
]:
    try:
        cmds.loadPlugin(plugin, quiet=True)
    except RuntimeError as e:  # plugin not installed for this Maya version
        log.write("skip %s: %s\n" % (node_type, e))
        continue
    set_path(cmds.createNode(node_type), attr, value)
save("deps")

# names: duplicate short names, namespaces and connections, for renaming
cmds.file(new=True, force=True)
for group in ("grpA", "grpB"):
    cmds.group(empty=True, name=group)
    cube = cmds.polyCube(name="cube")[0]
    cmds.parent(cube, group)
cmds.namespace(add="ns")
loc = cmds.spaceLocator(name="ns:target")[0]
cmds.connectAttr("|grpA|cube.translate", loc + ".translate")
cmds.connectAttr("|grpB|cube.rotate", loc + ".rotate")
cmds.parentConstraint(loc, "grpA")
cmds.sets("|grpA|cube", "|grpB|cube", name="cubeSet")
save("names")

# refs: nested, duplicated and deferred references, plus edits on referenced nodes
cmds.file(new=True, force=True)
cmds.file("$PY_MAYA_SAMPLES/deps.mb", reference=True, namespace="deps")
cmds.file("$PY_MAYA_SAMPLES/ref_child.mb", reference=True, namespace="a")
cmds.file("$PY_MAYA_SAMPLES/ref_child.mb", reference=True, namespace="b")
cmds.file(
    "$PY_MAYA_SAMPLES/ref_child.ma",
    reference=True,
    namespace="late",
    deferReference=True,
)
cmds.setAttr("a:refCube.translateX", 5)
set_path("deps:diffuseTex", "fileTextureName", "P:/edited/in/parent.exr")
# Links between local and referenced nodes, which a rename must follow
local = cmds.spaceLocator(name="localLoc")[0]
cmds.connectAttr("a:refCube.translate", local + ".translate")
cmds.connectAttr(local + ".rotate", "b:refCube.rotate")
cmds.parent(cmds.group(empty=True, name="localGrp"), "a:refCube")
save("refs")

# refedits: one reference edit of each kind on a referenced cube
cmds.file(new=True, force=True)
cmds.file("$PY_MAYA_SAMPLES/ref_child.mb", reference=True, namespace="e")
local_grp = cmds.group(empty=True, name="localGrp")
local = cmds.spaceLocator(name="localLoc")[0]
cmds.setAttr("e:refCube.translateX", 2)
cmds.addAttr("e:refCube", longName="note", dataType="string")
set_path("e:refCube", "note", "P:/note.txt")
cmds.connectAttr("e:refCube.translate", local + ".translate")
cmds.connectAttr(local + ".rotate", "e:refCube.rotate")
cmds.disconnectAttr("e:polyCube1.output", "e:refCubeShape.inMesh")
cmds.parent("e:refCube", local_grp)
cmds.lockNode("e:refCubeShape", lock=True)
shader = cmds.shadingNode("lambert", asShader=True, name="localLambert")
group = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name="localSG")
cmds.connectAttr(shader + ".outColor", group + ".surfaceShader")
cmds.sets("e:refCubeShape", edit=True, forceElement=group)
cmds.connectAttr("e:refCube.scaleX", "e:refCube.scaleY")
cmds.setAttr("e:refCube.translateZ", lock=True)
cmds.setAttr("e:refCube.translateY", lock=True)
cmds.setAttr("e:refCube.translateY", lock=False)
cmds.deleteAttr("e:refCube.extra")
save("refedits")

# refs_prefix: a reference made with a renaming prefix and no namespace
cmds.file(new=True, force=True)
cmds.file(
    "$PY_MAYA_SAMPLES/ref_child.mb",
    reference=True,
    defaultNamespace=True,
    renamingPrefix="pre",
)
local = cmds.spaceLocator(name="localLoc")[0]
cmds.setAttr("refCube.translateX", 2)
cmds.connectAttr(local + ".rotate", "refCube.rotate")
save("refs_prefix")


# rename_probe: what else a rename touches (deep duplicate paths, shapes,
# expressions, string attributes, externalContentTable)
cmds.file(new=True, force=True)
root = cmds.group(empty=True, name="root")
for branch in ("a", "c"):
    b = cmds.group(
        empty=True, name="b", parent=cmds.group(empty=True, name=branch, parent=root)
    )
    # A unique name until parented: Maya 2018 returns short, ambiguous names
    cmds.rename(cmds.parent(cmds.spaceLocator(name="leafTmp")[0], b)[0], "leaf")
cmds.createNode("multiplyDivide", name="md1")
cmds.connectAttr("|root|a|b|leaf.translateX", "md1.input1X")
cmds.connectAttr("|root|c|b|leaf.translateY", "md1.input1Y")
box = cmds.polyCube(name="box")[0]
orig = cmds.createNode("mesh", name="boxShapeOrig", parent=box)
cmds.setAttr(orig + ".intermediateObject", 1)
ball = cmds.polySphere(name="ball")[0]
cmds.rename(ball + "|ballShape", "customName")
cmds.expression(
    name="expr1", string="box.translateX = time * 2;\nball.translateY = box.translateX;"
)
cmds.addAttr("ball", longName="targetName", dataType="string")
set_path("ball", "targetName", "box")
set_path(
    cmds.shadingNode("file", asTexture=True, name="tex1"),
    "fileTextureName",
    "P:/probe/tex.exr",
)
cmds.loadPlugin("gpuCache", quiet=True)
cache = cmds.createNode(
    "gpuCache", name="cache1", parent=cmds.createNode("transform", name="cacheParent")
)
set_path(cache, "cacheFileName", "P:/probe/cache.abc")
save("rename_probe")

# longstrings: strings long enough for Maya to split them in .ma
cmds.file(new=True, force=True)
cmds.file("$PY_MAYA_SAMPLES/ref_child.mb", reference=True, namespace="l")
long_text = "P:/" + "/".join("folder%03d" % i for i in range(400)) + "/long.exr"
note = cmds.createNode("transform", name="noteHolder")
cmds.addAttr(note, longName="longNote", dataType="string")
set_path(note, "longNote", long_text)
cmds.addAttr("l:refCube", longName="longNote", dataType="string")
set_path("l:refCube", "longNote", long_text)
save("longstrings")

# instances: one shape under two transforms
cmds.file(new=True, force=True)
hero = cmds.polyCube(name="hero")[0]
cmds.parent(
    cmds.instance(hero, name="heroInstance")[0], cmds.group(empty=True, name="copies")
)
save("instances")

# units: values and flags of every kind, in metres, degrees and ntsc so that
# .mb (centimetres, radians, ticks) and .ma (scene units) differ
cmds.file(new=True, force=True)
cmds.currentUnit(linear="m", angle="deg", time="ntsc")
values = cmds.createNode("transform", name="values")
cmds.setAttr(values + ".t", 1, 2, 3)
cmds.setAttr(values + ".r", 10, 20, 30)
cmds.setAttr(values + ".s", 1, 2, 0.5)
cmds.setAttr(values + ".ro", 2)
cmds.setAttr(values + ".it", False)
locks = cmds.createNode("transform", name="locks")
cmds.setAttr(locks + ".t", 4, 5, 6)
cmds.setAttr(locks + ".t", lock=True)
cmds.setAttr(locks + ".rx", lock=True)
cmds.setAttr(locks + ".rz", keyable=False)
cmds.setAttr(locks + ".rz", channelBox=True)
cmds.setAttr(locks + ".ro", keyable=True)
cmds.setAttr(locks + ".v", keyable=False)
color = cmds.createNode("transform", name="color")
cmds.setAttr(color + ".ove", True)
cmds.setAttr(color + ".ovrgbf", True)
cmds.setAttr(color + ".ovrgb", 1, 0.5, 0)
# More than 250 elements: .ma splits the range
cmds.polyPlane(name="range", sx=20, sy=20, ch=False)
for i in range(300):
    cmds.setAttr("rangeShape.pt[%d]" % i, 0, 0.01 * i, 0)
anim = cmds.createNode("transform", name="anim")
cmds.setKeyframe(anim, attribute="tx", time=1, value=1)
cmds.setKeyframe(anim, attribute="tx", time=30, value=2)
cmds.setKeyframe(anim, attribute="rx", time=15, value=90)
cmds.setKeyframe(anim, attribute="sx", time=10, value=3)
added = cmds.createNode("transform", name="added")
cmds.addAttr(
    added, longName="distance", shortName="dst", attributeType="doubleLinear", dv=3
)
cmds.setAttr(added + ".dst", 0.5)
cmds.addAttr(added, longName="angle", shortName="ang", attributeType="doubleAngle")
cmds.setAttr(added + ".ang", 45)
cmds.addAttr(added, longName="moment", shortName="mmt", attributeType="time")
cmds.setKeyframe(added, attribute="mmt", time=1, value=5)
cmds.setKeyframe(added, attribute="mmt", time=10, value=20)
cmds.addAttr(added, longName="position", shortName="pos", attributeType="double3")
for axis in "XYZ":
    cmds.addAttr(
        added,
        longName="position" + axis,
        shortName="pos" + axis,
        attributeType="doubleLinear",
        parent="position",
    )
cmds.setAttr(added + ".pos", 1, 2, 3)
cmds.addAttr(added, longName="cells", shortName="cls", attributeType="long2")
for axis in "XY":
    cmds.addAttr(
        added,
        longName="cells" + axis,
        shortName="cls" + axis,
        attributeType="long",
        parent="cells",
    )
cmds.setAttr(added + ".cls", 4, -5)
matrix = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 2, 3, 1]
cmds.addAttr(added, longName="dataMatrix", shortName="dmx", dataType="matrix")
cmds.setAttr(added + ".dmx", matrix, type="matrix")
cmds.addAttr(added, longName="attrMatrix", shortName="amx", attributeType="matrix")
cmds.setAttr(added + ".amx", matrix, type="matrix")
cmds.addAttr(added, longName="doubles", shortName="dbs", dataType="doubleArray")
cmds.setAttr(added + ".dbs", [1.5, 2.5], type="doubleArray")
cmds.addAttr(added, longName="ints", shortName="ins", dataType="Int32Array")
cmds.setAttr(added + ".ins", [1, -2, 3], type="Int32Array")
cmds.addAttr(added, longName="points", shortName="pts", dataType="pointArray")
cmds.setAttr(added + ".pts", 2, (1, 2, 3, 1), (4, 5, 6, 1), type="pointArray")
cmds.addAttr(added, longName="vectors", shortName="vcs", dataType="vectorArray")
cmds.setAttr(added + ".vcs", 2, (1, 2, 3), (4, 5, 6), type="vectorArray")
cmds.addAttr(added, longName="sparse", shortName="spr", attributeType="double", m=True)
cmds.setAttr(added + ".spr[0]", 1)
cmds.setAttr(added + ".spr[5]", 2)
sequence = cmds.shadingNode("file", asTexture=True, name="sequence")
cmds.setAttr(sequence + ".fe", 12)
cmds.setAttr(sequence + ".ufe", True)
posed = cmds.createNode("transform", name="posed")
cmds.setAttr(posed + ".t", 1, 2, 3)
cmds.setAttr(posed + ".r", 10, 20, 30)
cmds.setAttr(posed + ".rp", 1, 1, 1)
cmds.dagPose(posed, save=True, name="posedPose")
cmds.setAttr("defaultResolution.w", 1280)
cmds.currentTime(7.5)
save("units")

# flags: keyable and channel box, which Maya keeps exclusive, on numbers,
# compounds, strings, matrices and multis
cmds.file(new=True, force=True)
cb_on_keyable = cmds.createNode("transform", name="cbOnKeyable")
cmds.setAttr(cb_on_keyable + ".tx", channelBox=True)
cmds.setAttr(cb_on_keyable + ".r", channelBox=True)
cmds.setAttr(cb_on_keyable + ".s", keyable=False)
keyable_on_cb = cmds.createNode("transform", name="keyableOnCb")
cmds.setAttr(keyable_on_cb + ".ro", channelBox=True)
cmds.setAttr(keyable_on_cb + ".ro", keyable=True)
notes = cmds.createNode("transform", name="notes")
for name, keyable, value, flags in [
    ("noteK", False, "k", {"keyable": True}),
    ("noteCb", False, "cb", {"channelBox": True}),
    ("noteDef", True, "def", {}),
    ("noteDefOff", True, "off", {"keyable": False}),
    ("noteEmptyK", False, None, {"keyable": True}),
]:
    cmds.addAttr(notes, longName=name, dataType="string", keyable=keyable)
    if value is not None:
        cmds.setAttr(notes + "." + name, value, type="string")
    if flags:
        cmds.setAttr(notes + "." + name, **flags)
matrices = cmds.createNode("transform", name="matrices")
cmds.addAttr(matrices, longName="matK", dataType="matrix")
cmds.setAttr(matrices + ".matK", matrix, type="matrix")
cmds.setAttr(matrices + ".matK", keyable=True)
multis = cmds.createNode("transform", name="multis")
cmds.addAttr(multis, longName="mltK", attributeType="double", multi=True)
cmds.setAttr(multis + ".mltK[0]", 1)
cmds.setAttr(multis + ".mltK[1]", 2)
cmds.setAttr(multis + ".mltK", keyable=True)
cmds.setAttr(multis + ".mltK[1]", channelBox=True)
save("flags")

# geometry: one node per typed geometry value, in metres so that points
# change with the unit
cmds.file(new=True, force=True)
cmds.currentUnit(linear="m")
cmds.curve(
    name="curve", degree=3, point=[(0, 0, 0), (1, 2, 0), (2, -1, 0.5), (3, 0, 1)]
)
cmds.circle(name="circle", radius=0.5, constructionHistory=False)
cmds.nurbsPlane(name="surface", patchesU=2, patchesV=1, constructionHistory=False)
latticed = cmds.polyCube(name="latticed", constructionHistory=False)[0]
cmds.lattice(latticed, divisions=(2, 3, 2), name="cage")
cmds.move(0, 0.1, 0, "cageLattice.pt[0][0][0]", relative=True)
creased = cmds.polyCube(name="creased", constructionHistory=False)[0]
cmds.polyCrease(creased + ".e[0:3]", value=2.0)
cmds.polyCrease(creased + ".vtx[0:1]", vertexValue=1.5)
cmds.delete(creased, constructionHistory=True)
holder = cmds.createNode("network", name="meshHolder")
cmds.addAttr(holder, longName="meshData", shortName="md", dataType="mesh")
cmds.connectAttr(creased + "Shape.outMesh", holder + ".md")
cmds.dgeval(holder + ".md")
cmds.disconnectAttr(creased + "Shape.outMesh", holder + ".md")
# Colour sets longer than one `.ma` statement, which `.mb` keeps with 3
# numbers per colour when RGB and 1 when alpha
coloured = cmds.polySphere(name="coloured", constructionHistory=False)[0]
selection = om.MSelectionList()
selection.add(coloured)
coloured_mesh = om.MFnMesh(selection.getDagPath(0))
vertices = list(range(coloured_mesh.numVertices))
for color_set, representation in (
    ("rgbSet", om.MFnMesh.kRGB),
    ("alphaSet", om.MFnMesh.kAlpha),
):
    coloured_mesh.createColorSet(color_set, False, rep=representation)
    coloured_mesh.setCurrentColorSetName(color_set)
    colours = [
        om.MColor((i % 10 / 10.0, i % 7 / 7.0, i % 5 / 5.0, i % 3 / 3.0))
        for i in vertices
    ]
    coloured_mesh.setVertexColors(colours, vertices, rep=representation)
# A mesh value with no UV set, which only MEL text makes. A shape keeps map1
holder = cmds.createNode("network", name="noUvHolder")
cmds.addAttr(holder, longName="meshData", shortName="md", dataType="mesh")
mel.eval(
    'setAttr "noUvHolder.md" -type "mesh" "verts" 3 0 0 0 1 0 0 0 1 0'
    ' "edges" 3 0 1 1 1 2 1 2 0 1 "faces" 1 3 0 1 2'
    ' "creaseEdges" 1 1 2 "e" 1 0 "cr" 1 0.5;'
)
save("geometry")

# arrays: Int64Array and matrixArray values, in millimetres so that a unit
# conversion would show. MEL gives each 64-bit number as its low and high
# 32-bit halves, Python setAttr sets no matrixArray
cmds.file(new=True, force=True)
cmds.currentUnit(linear="mm")
int64s = cmds.createNode("network", name="int64s")
for name, words in (
    ("small", "4 1 2 3 4"),
    ("minusOne", "2 4294967295 4294967295"),
    ("lowTopBit", "2 2147483648 4294967295"),
    ("highOnly", "2 0 2147483648"),
    ("none", "0"),
):
    cmds.addAttr(int64s, longName=name, dataType="Int64Array")
    mel.eval('setAttr -type "Int64Array" int64s.%s %s' % (name, words))
matrix_arrays = cmds.createNode("network", name="matrixArrays")
for name, numbers in (
    ("two", [matrix, [0.5, 0.25, 0, 0, 0, 2, 0, 0, 0, 0, 3, 0, 0.1, 0.2, 0.3, 1]]),
    ("none", []),
):
    cmds.addAttr(matrix_arrays, longName=name, dataType="matrixArray")
    selection = om.MSelectionList()
    selection.add(matrix_arrays + "." + name)
    array = om.MMatrixArray()
    for values in numbers:
        array.append(om.MMatrix(values))
    data = om.MFnMatrixArrayData().create(array)
    selection.getPlug(0).setMObject(data)
save("arrays")


# trims: trimmed surfaces, in metres so that trim curve points change with
# the unit. `trim -selected 1` drops the regions at the locators, 0 keeps them
def trimmed_plane(name, squares, locators, selected):
    """A plane trimmed by squares drawn on it, deleted after the trim so
    that no curve stays under the surface."""
    surface = cmds.nurbsPlane(
        name=name, width=10, patchesU=4, patchesV=4, constructionHistory=False
    )[0]
    curves = []
    for low, high in squares:
        points = [(low, low), (high, low), (high, high), (low, high), (low, low)]
        curves.append(cmds.curveOnSurface(surface, uv=points, degree=1))
    cmds.trim(
        [surface] + curves,
        locatorU=[u for u, _ in locators],
        locatorV=[v for _, v in locators],
        selected=selected,
        constructionHistory=False,
    )
    cmds.delete(curves)
    return surface


cmds.file(new=True, force=True)
cmds.currentUnit(linear="m")
rational = cmds.curve(
    name="rationalOuter",
    degree=2,
    pointWeight=[
        (0, 0, 0, 1),
        (5, 0, 0, 0.5),
        (5, 0, 5, 1),
        (0, 0, 5, 0.5),
        (0, 0, 0, 1),
    ],
    knot=[0, 0, 1, 2, 3, 3],
)
inner = cmds.circle(name="innerCircle", normal=(0, 1, 0), center=(2.5, 0, 2.5))[0]
cmds.planarSrf(rational, inner, name="planarHole", constructionHistory=False)
cmds.delete(rational, inner)
trimmed_plane("squareHole", [(0.3, 0.7)], [(0.5, 0.5)], 1)
trimmed_plane("twoRegions", [(0.1, 0.4), (0.6, 0.9)], [(0.25, 0.25), (0.75, 0.75)], 0)
trimmed_plane("island", [(0.2, 0.8), (0.4, 0.6)], [(0.1, 0.1), (0.5, 0.5)], 0)
surface = trimmed_plane("flipped", [(0.3, 0.7)], [(0.5, 0.5)], 0)
cmds.reverseSurface(
    surface, direction=0, constructionHistory=False, replaceOriginal=True
)
# With history the shape holds neither `cc` nor `tf`
outline = cmds.circle(name="historyOutline", normal=(0, 1, 0), center=(10, 0, 0))[0]
cmds.planarSrf(outline, name="trimHistory")
# A `.mb` saved right after `trim` or `reverseSurface` with no history holds
# the surface from before them, until something reads it
for shape in cmds.ls(type="nurbsSurface"):
    cmds.getAttr(shape + ".spansU")
save("trims")


# underworld: curves drawn on a surface sit under its shape, after `->` in
# their paths. Planes a and b share their shape and curve names so that
# Maya writes paths, c has names of its own
def plane_with_curve(transform, shape, curve, trimmed):
    surface = cmds.nurbsPlane(name=transform, constructionHistory=False)[0]
    shape_path = cmds.listRelatives(surface, shapes=True, fullPath=True)[0]
    cmds.rename(shape_path, shape)
    points = [(0.3, 0.3), (0.7, 0.3), (0.7, 0.7), (0.3, 0.7), (0.3, 0.3)]
    drawn = cmds.curveOnSurface(surface, uv=points, degree=1)
    drawn = cmds.rename(drawn, curve)
    drawn_shape = cmds.listRelatives(drawn, shapes=True, fullPath=True)[0]
    cmds.rename(drawn_shape, curve + "Shape")
    if trimmed:
        curve_path = cmds.ls(drawn, long=True)[0]
        cmds.trim(surface, curve_path, locatorU=0.5, locatorV=0.5, selected=1)


cmds.file(new=True, force=True)
plane_with_curve("a", "planeShape", "curve1", True)
plane_with_curve("b", "planeShape", "curve1", True)
plane_with_curve("c", "soloShape", "soloCurve", False)
holder = cmds.createNode("network", name="holder")
cmds.addAttr(holder, longName="watch", attributeType="double")
cmds.connectAttr("|a|planeShape->|curve1.tx", holder + ".watch")
save("underworld")

# queries: what the query commands answer that no other scene holds, plugs
# driven by other plugs, the flags and limits of added attributes, enum
# names, sets of components, each kind of data, compounds and multis,
# plugs that take any data, nodes in the default lists of materials and
# textures or out of them, and animation curves read where no key is
# interpolated. In metres so that lengths differ from `.mb`
cmds.file(new=True, force=True)
cmds.currentUnit(linear="m", angle="deg")
source = cmds.createNode("transform", name="source")
cmds.setAttr(source + ".t", 1.5, 2, 3)
cmds.setAttr(source + ".r", 30, 0, 0)
cmds.setAttr(source + ".s", 2, 1, 1)
cmds.setAttr(source + ".ro", 3)
cmds.setAttr(source + ".ro", keyable=True)
cmds.setAttr(source + ".v", False)
direct = cmds.createNode("transform", name="direct")
cmds.connectAttr(source + ".tx", direct + ".tx")
whole = cmds.createNode("transform", name="whole")
cmds.connectAttr(source + ".t", whole + ".t")
mixed = cmds.createNode("transform", name="mixed")
cmds.setAttr(mixed + ".t", 7, 8, 9)
cmds.connectAttr(source + ".ty", mixed + ".ty")
chained = cmds.createNode("transform", name="chained")
cmds.connectAttr(direct + ".tx", chained + ".tz")
crossed = cmds.createNode("transform", name="crossed")
cmds.connectAttr(source + ".tx", crossed + ".sy")
cmds.connectAttr(source + ".rx", crossed + ".sz")
cmds.connectAttr(source + ".sx", crossed + ".tx")
cmds.connectAttr(source + ".v", crossed + ".v")
cmds.connectAttr(source + ".ro", crossed + ".ro")
shown = cmds.createNode("transform", name="shown")
cmds.addAttr(shown, longName="hiddenOne", attributeType="double", hidden=True)
cmds.addAttr(shown, longName="noRead", attributeType="double", readable=False)
cmds.addAttr(shown, longName="noWrite", attributeType="double", writable=False)
cmds.addAttr(shown, longName="tint", attributeType="float3", usedAsColor=True)
for channel in "RGB":
    cmds.addAttr(shown, longName="tint" + channel, attributeType="float", parent="tint")
cmds.addAttr(
    shown,
    longName="choice",
    attributeType="enum",
    enumName="low:mid=5:high",
    keyable=True,
)
cmds.setAttr(shown + ".choice", 5)
cmds.addAttr(
    shown,
    longName="ranged",
    attributeType="doubleLinear",
    minValue=0.5,
    maxValue=2,
    softMinValue=0.75,
    softMaxValue=1.5,
    defaultValue=1,
)
cmds.addAttr(
    shown, longName="turn", attributeType="doubleAngle", minValue=-90, maxValue=90
)
cmds.addAttr(shown, longName="link", attributeType="message")
cmds.addAttr(shown, longName="atMatrix", attributeType="matrix")
cmds.addAttr(shown, longName="driven", attributeType="double")
cmds.connectAttr(source + ".sx", shown + ".driven")
cmds.connectAttr(source + ".message", shown + ".link")
block = cmds.polyCube(name="block", constructionHistory=False)[0]
cmds.sets(block + ".f[0:2]", name="faceSet")
cmds.sets(block + ".vtx[0]", block + ".vtx[3]", name="vertexSet")
cmds.sets(source, block + ".e[1]", name="mixedSet")
# Each kind of data, with a value and with none
kinds = cmds.createNode("network", name="kinds")
KIND_VALUES = (
    ("string", '"text"'),
    ("stringArray", '2 "a" "b"'),
    ("doubleArray", "2 1.5 2.5"),
    ("floatArray", "2 1.5 0.1"),
    ("Int32Array", "2 1 -2"),
    ("Int64Array", "2 1 -2"),
    ("vectorArray", "2 1 2 3 4 5 6"),
    ("pointArray", "2 1 2 3 1 4 5 6 1"),
    ("matrixArray", "1 1 0 0 0 0 1 0 0 0 0 1 0 1 2 3 1"),
    ("componentList", '2 "vtx[0]" "vtx[3:5]"'),
    ("matrix", "1 0 0 0 0 1 0 0 0 0 1 0 1 2 3 1"),
)
for data_type, words in KIND_VALUES:
    title = data_type[0].upper() + data_type[1:]
    cmds.addAttr(kinds, longName="empty" + title, dataType=data_type)
    cmds.addAttr(kinds, longName="held" + title, dataType=data_type)
    mel.eval('setAttr -type "%s" kinds.held%s %s' % (data_type, title, words))
cmds.addAttr(kinds, longName="emptyLattice", dataType="lattice")
cmds.addAttr(kinds, longName="emptyMesh", dataType="mesh")
cmds.addAttr(kinds, longName="heldMesh", dataType="mesh")
cmds.connectAttr(block + "Shape.outMesh", kinds + ".heldMesh")


# Compounds and multis, which getAttr shows as numbers or refuses
def add_compound(node, name, children, multi=False):
    cmds.addAttr(
        node,
        longName=name,
        attributeType="compound",
        numberOfChildren=len(children),
        multi=multi,
    )
    for suffix, flags in children:
        cmds.addAttr(node, longName=name + suffix, parent=name, **flags)


DOUBLE = {"attributeType": "double"}
LONG = {"attributeType": "long"}
compounds = cmds.createNode("network", name="compounds")
add_compound(compounds, "pair", [("A", DOUBLE), ("B", LONG)])
add_compound(
    compounds,
    "whole",
    [("A", LONG), ("B", {"attributeType": "short"}), ("C", {"attributeType": "bool"})],
)
add_compound(
    compounds,
    "picks",
    [("A", {"attributeType": "enum", "enumName": "x:y"}), ("B", LONG)],
)
add_compound(
    compounds,
    "measures",
    [
        ("A", DOUBLE),
        ("B", {"attributeType": "doubleAngle"}),
        ("C", {"attributeType": "doubleLinear"}),
        ("D", {"attributeType": "time"}),
    ],
)
add_compound(
    compounds,
    "toggles",
    [("A", {"attributeType": "bool"}), ("B", {"attributeType": "bool"})],
)
add_compound(compounds, "labelled", [("A", DOUBLE), ("B", {"dataType": "string"})])
add_compound(compounds, "linked", [("A", DOUBLE), ("B", {"attributeType": "message"})])
cmds.addAttr(compounds, longName="nested", attributeType="compound", numberOfChildren=2)
cmds.addAttr(compounds, longName="nestedV", attributeType="double3", parent="nested")
for axis in "XYZ":
    cmds.addAttr(
        compounds, longName="nestedV" + axis, attributeType="double", parent="nestedV"
    )
cmds.addAttr(compounds, longName="nestedW", attributeType="double", parent="nested")
cmds.addAttr(compounds, longName="holds", attributeType="compound", numberOfChildren=2)
cmds.addAttr(
    compounds, longName="holdsList", attributeType="double", multi=True, parent="holds"
)
cmds.addAttr(compounds, longName="holdsOne", attributeType="double", parent="holds")
add_compound(compounds, "pairs", [("A", DOUBLE), ("B", DOUBLE)], multi=True)
add_compound(compounds, "noPairs", [("A", DOUBLE), ("B", DOUBLE)], multi=True)
cmds.addAttr(compounds, longName="numbers", attributeType="double", multi=True)
cmds.addAttr(compounds, longName="noNumbers", attributeType="double", multi=True)
cmds.addAttr(compounds, longName="wholes", attributeType="long", multi=True)
cmds.addAttr(compounds, longName="switches", attributeType="bool", multi=True)
cmds.addAttr(compounds, longName="followers", attributeType="double", multi=True)
cmds.addAttr(compounds, longName="texts", dataType="string", multi=True)
cmds.addAttr(compounds, longName="noTexts", dataType="string", multi=True)
cmds.addAttr(compounds, longName="vectors", attributeType="double3", multi=True)
for axis in "XYZ":
    cmds.addAttr(
        compounds, longName="vectors" + axis, attributeType="double", parent="vectors"
    )
cmds.addAttr(compounds, longName="links", attributeType="message", multi=True)
cmds.setAttr(compounds + ".pair", 1.5, 2)
cmds.setAttr(compounds + ".whole", 3, 4, True)
cmds.setAttr(compounds + ".picksA", 1)
cmds.setAttr(compounds + ".togglesA", True)
cmds.setAttr(compounds + ".measures", 1, 90, 2, 12)
cmds.setAttr(compounds + ".labelledA", 1.5)
cmds.setAttr(compounds + ".labelledB", "x", type="string")
cmds.setAttr(compounds + ".nestedV", 1, 2, 3)
cmds.setAttr(compounds + ".nestedW", 4)
cmds.setAttr(compounds + ".holdsList[0]", 1)
cmds.setAttr(compounds + ".holdsList[2]", 2)
cmds.setAttr(compounds + ".holdsOne", 3)
cmds.setAttr(compounds + ".pairs[0]", 1, 2)
cmds.setAttr(compounds + ".pairs[3]", 3, 4)
cmds.setAttr(compounds + ".numbers[0]", 1)
cmds.setAttr(compounds + ".numbers[4]", 2)
cmds.setAttr(compounds + ".wholes[0]", 3)
cmds.setAttr(compounds + ".wholes[2]", 4)
cmds.setAttr(compounds + ".switches[1]", True)
cmds.setAttr(compounds + ".followers[0]", 1)
cmds.connectAttr(source + ".sx", compounds + ".followers[1]")
cmds.setAttr(compounds + ".texts[0]", "a", type="string")
cmds.setAttr(compounds + ".texts[2]", "b", type="string")
cmds.setAttr(compounds + ".vectors[0]", 1, 2, 3)
cmds.setAttr(compounds + ".vectors[2]", 4, 5, 6)
cmds.connectAttr(source + ".message", compounds + ".links[0]")
# Plugs that take any data, each driven by another kind of plug
picked = cmds.createNode("choice", name="picked")
PICKED = (
    source + ".tx",
    source + ".t",
    source + ".rx",
    source + ".ro",
    source + ".v",
    source + ".message",
    kinds + ".heldString",
    kinds + ".heldStringArray",
    kinds + ".heldDoubleArray",
    kinds + ".heldComponentList",
    kinds + ".heldMatrix",
    kinds + ".heldInt64Array",
    block + "Shape.outMesh",
    block + ".instObjGroups[0]",
    compounds + ".pair",
    compounds + ".measures",
    compounds + ".measuresD",
    compounds + ".nested",
    compounds + ".labelled",
    compounds + ".wholes[0]",
    shown + ".tint",
    compounds + ".linked",
    compounds + ".picks",
    compounds + ".toggles",
)
for index, plug in enumerate(PICKED):
    cmds.connectAttr(plug, "%s.input[%d]" % (picked, index))
# Maya lists as materials and textures the nodes of its default lists,
# whatever their types, and no shader or texture made out of them
cmds.createNode("lambert", name="plainLambert")
cmds.createNode("file", name="plainFile")
cmds.shadingNode("lambert", asShader=True, name="listedLambert")
cmds.shadingNode("checker", asTexture=True, name="listedChecker")
cmds.connectAttr(
    cmds.createNode("multiplyDivide", name="utilityInMaterials") + ".message",
    "defaultShaderList1.shaders",
    nextAvailable=True,
)
cmds.connectAttr(
    cmds.createNode("lambert", name="lambertInTextures") + ".message",
    "defaultTextureList1.textures",
    nextAvailable=True,
)
# Animation curves at the time the scene is saved at, after the last key,
# at a key and before the first one
timed = cmds.createNode("transform", name="timed")
for attribute, keys in (
    ("tx", ((1, 1), (5, 2))),
    ("ty", ((2, 7), (10, 8), (20, 9))),
    ("rz", ((20, 45), (30, 90))),
):
    for time, value in keys:
        cmds.setKeyframe(timed + "." + attribute, time=time, value=value)
cmds.currentTime(10)
save("queries")

# refs_nested: a reference whose own references hold edits made from here
cmds.file(new=True, force=True)
cmds.file("$PY_MAYA_SAMPLES/refs.mb", reference=True, namespace="outer")
nest = cmds.spaceLocator(name="nestLoc")[0]
cmds.setAttr("outer:localLoc.scaleX", 9)
cmds.setAttr("outer:a:refCube.translateY", 4)
cmds.connectAttr("outer:b:refCube.scale", nest + ".scale")
cmds.parent("outer:a:refCube", cmds.group(empty=True, name="nestGrp"))
save("refs_nested")

# transforms: where transforms put what is under them, with pivots and their
# translations, shear, rotate orders and axes, joints that compensate their
# parent's scale or not, an offset parent matrix, a child that does not
# inherit its parent's transform and a mesh with a moved vertex. In
# millimetres and radians, so that lengths and angles differ from `.mb`
cmds.file(new=True, force=True)
cmds.currentUnit(linear="mm", angle="rad")
pivoted = cmds.createNode("transform", name="pivoted")
for attribute, values in (
    ("translate", (10, 20, 30)),
    ("rotate", (0.3, -0.5, 1.1)),
    ("scale", (1.5, 2, 0.5)),
    ("shear", (0.2, -0.1, 0.3)),
    ("rotatePivot", (4, -2, 6)),
    ("scalePivot", (-3, 5, 1)),
    ("rotatePivotTranslate", (1, 2, 3)),
    ("scalePivotTranslate", (-1, 0.5, 2)),
    ("rotateAxis", (0.2, 0.4, -0.3)),
):
    cmds.setAttr(pivoted + "." + attribute, *values)
cmds.setAttr(pivoted + ".rotateOrder", 2)
kid = cmds.createNode("transform", name="kid", parent=pivoted)
cmds.setAttr(kid + ".translate", 5, -6, 7)
cmds.setAttr(kid + ".rotate", -0.4, 0.8, 0.2)
cmds.setAttr(kid + ".scale", 0.5, 1.5, 2)
box = cmds.polyCube(name="box", constructionHistory=False)[0]
box = cmds.parent(box, kid, relative=True)[0]
cmds.setAttr(box + ".translate", 2, 0, -1)
cmds.move(3, 4, 5, box + ".vtx[2]", relative=True, objectSpace=True)
offset = cmds.createNode("transform", name="offset", parent=pivoted)
cmds.setAttr(
    offset + ".offsetParentMatrix",
    *[0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 10, 0, 0, 1],
    type="matrix",
)
cmds.setAttr(offset + ".translate", 1, 1, 1)
loose = cmds.createNode("transform", name="loose", parent=pivoted)
cmds.setAttr(loose + ".inheritsTransform", False)
cmds.setAttr(loose + ".translate", 7, 8, 9)
for order in range(6):
    turned = cmds.createNode("transform", name="order%d" % order)
    cmds.setAttr(turned + ".rotateOrder", order)
    cmds.setAttr(turned + ".rotate", 0.5, -0.7, 1.2)
cmds.select(clear=True)
root = cmds.joint(name="root", position=(0, 10, 0))
elbow = cmds.joint(name="elbow", position=(20, 30, 5))
tip = cmds.joint(name="tip", position=(40, 20, -10))
cmds.joint(root, edit=True, orientJoint="xyz", secondaryAxisOrient="yup", children=True)
cmds.setAttr(root + ".rotate", 0.1, 0.2, 0.3)
cmds.setAttr(root + ".scale", 2, 1, 1)
cmds.setAttr(elbow + ".rotate", -0.3, 0.1, 0.5)
cmds.setAttr(elbow + ".rotateAxis", 0.1, 0, 0.2)
cmds.setAttr(elbow + ".scale", 1, 0.5, 1.5)
cmds.setAttr(tip + ".segmentScaleCompensate", False)
cmds.select(clear=True)
save("transforms")

# points: the points and topology of shapes. Plain and tweaked meshes, a mesh
# Maya computes, a skinned mesh and its original, a curve, a surface and a
# lattice with moved points, an instance, a hidden mesh, a group of cubes, and
# extra UV and colour sets. In millimetres so that points differ from `.mb`
cmds.file(new=True, force=True)
cmds.currentUnit(linear="mm", angle="deg")
plain = cmds.polyCube(
    name="plainCube", width=20, height=10, depth=30, constructionHistory=False
)[0]
cmds.setAttr(plain + ".translate", 5, 0, -5)
cmds.setAttr(plain + ".rotate", 10, 20, 30)
cmds.polyUVSet(plain, create=True, uvSet="second")
cmds.polyColorSet(plain, create=True, colorSet="paint", representation="RGB")
tweaked = cmds.polyCube(name="tweaked", subdivisionsX=2, constructionHistory=False)[0]
cmds.setAttr(tweaked + ".translate", -20, 0, 0)
cmds.move(3, 4, 5, tweaked + ".vtx[1]", relative=True, objectSpace=True)
cmds.move(-1, 0, 2, tweaked + ".vtx[4]", relative=True, objectSpace=True)
history = cmds.polyCube(name="history", width=3)[0]
cmds.setAttr(history + ".translate", 0, 20, 0)
skinned = cmds.polyCube(name="skinned", subdivisionsY=3, constructionHistory=False)[0]
cmds.select(clear=True)
skin_root = cmds.joint(name="skinRoot", position=(0, -1, 0))
skin_tip = cmds.joint(name="skinTip", position=(0, 1, 0))
cmds.skinCluster(skin_root, skin_tip, skinned, name="skinned_skin")
cmds.setAttr(skin_tip + ".rotateZ", 30)
curve = cmds.curve(
    name="wavy", degree=3, point=[(0, 0, 0), (10, 5, 0), (20, 0, 5), (30, 10, 0)]
)
cmds.move(0, 3, 0, curve + ".cv[1]", relative=True)
surface = cmds.nurbsPlane(
    name="sheet", patchesU=2, patchesV=2, width=20, constructionHistory=False
)[0]
cmds.move(0, 4, 0, surface + ".cv[1][1]", relative=True)
latticed = cmds.polyCube(name="latticed", constructionHistory=False)[0]
cmds.setAttr(latticed + ".translate", 0, 0, 30)
cmds.lattice(latticed, divisions=(2, 3, 2), name="cage")
cmds.move(1, 2, 0, "cageLattice.pt[1][1][1]", relative=True)
solo = cmds.polyCube(name="solo", constructionHistory=False)[0]
cmds.setAttr(solo + ".translate", 0, 0, -30)
cmds.instance(solo, name="soloInstance")
cmds.setAttr("soloInstance.translate", 10, 0, -30)
hidden = cmds.polyCube(name="hidden", constructionHistory=False)[0]
cmds.setAttr(hidden + ".translate", 50, 50, 50)
cmds.setAttr(hidden + ".visibility", False)
inside = cmds.polyCube(name="inA", constructionHistory=False)[0]
other = cmds.polyCube(name="inB", constructionHistory=False)[0]
cmds.setAttr(other + ".translate", 4, 2, 0)
cubes = cmds.group(inside, other, name="cubes")
cmds.setAttr(cubes + ".translate", 0, -20, 0)
cmds.select(clear=True)
save("points")

# curves: animation curves, one per tangent type, infinity type and weighting,
# a rotation curve, a breakdown, a driven key and a curve nothing drives. Keys
# at uneven times and values, so that spline, clamped and plateau differ
cmds.file(new=True, force=True)
cmds.currentUnit(time="film")
KEYS = [(1, 0.0), (5, 4.0), (9, 3.5), (14, 8.0), (20, 8.0), (24, -2.0)]
TANGENTS = [
    "spline",
    "linear",
    "flat",
    "step",
    "stepnext",
    "clamped",
    "plateau",
    "auto",
]
if int(cmds.about(apiVersion=True)) >= 20240000:
    TANGENTS += ["autoease", "automix"]


def keyed(name, attribute="translateX", keys=KEYS):
    holder = cmds.createNode("transform", name=name)
    for frame, value in keys:
        cmds.setKeyframe(holder, attribute=attribute, time=frame, value=value)
    curve = cmds.listConnections(holder + "." + attribute, source=True)[0]
    return cmds.rename(curve, name + "Curve")


for tangent in TANGENTS:
    curve = keyed(tangent)
    cmds.keyTangent(curve, edit=True, inTangentType=tangent, outTangentType=tangent)
curve = keyed("mixed")
cmds.keyTangent(
    curve, edit=True, index=(1, 1), inTangentType="linear", outTangentType="flat"
)
cmds.keyTangent(
    curve, edit=True, index=(3, 3), inTangentType="clamped", outTangentType="step"
)
cmds.keyTangent(
    curve, edit=True, index=(4, 4), inTangentType="plateau", outTangentType="spline"
)
curve = keyed("fixed")
cmds.keyTangent(curve, edit=True, index=(2, 2), inAngle=30, outAngle=-20)
cmds.keyTangent(curve, edit=True, index=(3, 3), lock=False)
cmds.keyTangent(curve, edit=True, index=(3, 3), inAngle=60, outAngle=10)
for weighted in ("weightedSpline", "weightedFixed"):
    curve = keyed(weighted)
    cmds.keyTangent(curve, edit=True, weightedTangents=True)
    if weighted == "weightedFixed":
        cmds.keyTangent(curve, edit=True, weightLock=False)
        cmds.keyTangent(
            curve,
            edit=True,
            index=(1, 1),
            inAngle=20,
            inWeight=2,
            outAngle=-10,
            outWeight=5,
        )
        cmds.keyTangent(curve, edit=True, index=(4, 4), outWeight=0.5)
# setInfinity edits plugs, not curves
for infinity in ("constant", "linear", "cycle", "cycleRelative", "oscillate"):
    curve = keyed(infinity + "Infinity", keys=KEYS[:4])
    plug = infinity + "Infinity.translateX"
    cmds.setInfinity(plug, preInfinite=infinity, postInfinite=infinity)
curve = keyed("linearEnds", keys=KEYS[:4])
cmds.keyTangent(curve, edit=True, inTangentType="linear", outTangentType="linear")
cmds.setInfinity("linearEnds.translateX", preInfinite="linear", postInfinite="linear")
keyed(
    "turned", attribute="rotateY", keys=[(1, 0.0), (6, 90.0), (12, 45.0), (18, 400.0)]
)
keyed("scaled", attribute="scaleZ", keys=[(1, 1.0), (10, 3.0), (16, 0.5)])
curve = keyed("broken", keys=KEYS[:5])
cmds.keyframe(curve, edit=True, index=(2, 2), breakdown=True)
keyed("single", keys=[(7, 3.0)])
driver = cmds.createNode("transform", name="driver")
cmds.setAttr(driver + ".translateY", 2.5)
drivenNode = cmds.createNode("transform", name="driven")
for value, result in ((0.0, 0.0), (1.0, 10.0), (4.0, -5.0)):
    cmds.setDrivenKeyframe(
        drivenNode + ".translateX",
        currentDriver=driver + ".translateY",
        driverValue=value,
        value=result,
    )
cmds.currentTime(11)
save("curves")

# rig: a joint chain with an IK handle, constraints of each kind, limits, a
# skinned mesh with painted weights, a blend shape and a camera with a film
# back. Maya's own rig nodes, for the queries scripts make of rigs
cmds.file(new=True, force=True)
cmds.select(clear=True)
hip = cmds.joint(name="hip", position=(0, 10, 0))
knee = cmds.joint(name="knee", position=(0, 5, 1))
ankle = cmds.joint(name="ankle", position=(0, 0, 0))
cmds.joint(hip, edit=True, orientJoint="xyz", secondaryAxisOrient="yup", children=True)
handle = cmds.ikHandle(
    name="legIk", startJoint=hip, endEffector=ankle, solver="ikRPsolver"
)
cmds.select(clear=True)
leader = cmds.createNode("transform", name="leader")
cmds.setAttr(leader + ".translate", 1, 2, 3)
other = cmds.createNode("transform", name="other")
cmds.setAttr(other + ".translate", -2, 0, 1)
follower = cmds.createNode("transform", name="follower")
cmds.parentConstraint(leader, other, follower, maintainOffset=True, name="followParent")
pointed = cmds.createNode("transform", name="pointed")
cmds.pointConstraint(leader, pointed, name="pointAt")
oriented = cmds.createNode("transform", name="oriented")
cmds.orientConstraint(leader, other, oriented, name="orientTo")
aimed = cmds.createNode("transform", name="aimed")
cmds.aimConstraint(leader, aimed, name="aimAt", aimVector=(0, 1, 0))
scaled = cmds.createNode("transform", name="scaled")
cmds.scaleConstraint(other, scaled, name="scaleTo")
limited = cmds.createNode("transform", name="limited")
cmds.transformLimits(
    limited,
    translationX=(-1, 2),
    enableTranslationX=(True, True),
    rotationY=(-45, 30),
    enableRotationY=(False, True),
)
cmds.select(clear=True)
body = cmds.polyCylinder(
    name="body", height=10, subdivisionsHeight=4, constructionHistory=False
)[0]
cmds.setAttr(body + ".translateY", 5)
cmds.skinCluster(
    hip, knee, ankle, body, name="bodySkin", toSelectedBones=True, maximumInfluences=2
)
cmds.skinPercent(
    "bodySkin", body + ".vtx[0]", transformValue=[(hip, 0.25), (knee, 0.75)]
)
blob = cmds.polySphere(name="blob", constructionHistory=False)[0]
bump = cmds.polySphere(name="bump", constructionHistory=False)[0]
cmds.move(0, 1, 0, bump + ".vtx[0:10]", relative=True)
cmds.blendShape(bump, blob, name="blobShapes")
cmds.setAttr("blobShapes.w[0]", 0.4)
camera = cmds.camera(
    name="shotCam",
    focalLength=50,
    horizontalFilmAperture=1.417,
    verticalFilmAperture=0.945,
)
cmds.setAttr(camera[1] + ".lensSqueezeRatio", 1.2)
cmds.select(clear=True)
save("rig")


# layers: a keyed cube in a base layer and two animation layers, one under
# the other, weighted, muted and locked, for the queries of layers
cmds.file(new=True, force=True)
box = cmds.polyCube(name="box", constructionHistory=False)[0]
cmds.setKeyframe(box + ".tx", time=1, value=0)
cmds.setKeyframe(box + ".tx", time=10, value=5)
upper = cmds.animLayer("layerA")
cmds.animLayer(upper, edit=True, attribute=[box + ".tx", box + ".ty"])
cmds.setKeyframe(box + ".tx", time=1, value=1, animLayer=upper)
cmds.setKeyframe(box + ".ty", time=1, value=2, animLayer=upper)
lower = cmds.animLayer("layerB", parent=upper)
cmds.animLayer(lower, edit=True, attribute=[box + ".tz"])
cmds.setKeyframe(box + ".tz", time=5, value=3, animLayer=lower)
cmds.animLayer(upper, edit=True, weight=0.5)
cmds.animLayer(lower, edit=True, mute=True, lock=True)
save("layers")

# constraints: orient and parent constraints on nodes turned wide, in every
# rotate order, with offsets, two targets, targets under turned parents,
# sheared parents on either side and an offset parent matrix. The rotations
# Maya gives and the last rotation each constraint stores
cmds.file(new=True, force=True)
fixed = random.Random(23)


def spread(wide):
    return [fixed.uniform(-wide, wide) for _ in range(3)]


def turned(name, wide, parent=None, order=0, sheared=False):
    if parent:
        node = cmds.createNode("transform", name=name, parent=parent)
    else:
        node = cmds.createNode("transform", name=name)
    cmds.setAttr(node + ".rotateOrder", order)
    cmds.setAttr(node + ".rotate", *spread(wide))
    cmds.setAttr(node + ".translate", *spread(5))
    if sheared:
        cmds.setAttr(node + ".scale", *[fixed.uniform(0.5, 2) for _ in range(3)])
        cmds.setAttr(node + ".shear", *spread(0.4))
    return node


for index in range(48):
    kind = (cmds.parentConstraint, cmds.orientConstraint)[index % 2]
    order = int(fixed.random() * 6)
    above = turned("above%d" % index, 170, sheared=index % 6 == 4)
    driven = turned("driven%d" % index, 60, above, order)
    if index % 12 == 10:
        frame = turned("frame%d" % index, 90)
        matrix = cmds.xform(frame, query=True, matrix=True)
        cmds.setAttr(driven + ".offsetParentMatrix", matrix, type="matrix")
        cmds.delete(frame)
    holder = None
    if index % 4 == 3:
        holder = turned("holder%d" % index, 170, sheared=index % 8 == 3)
    wide = 300 if index % 16 < 8 else 100
    order = int(fixed.random() * 6)
    targets = [turned("target%d_0" % index, wide, holder, order)]
    if index % 8 >= 6:
        # A second target turned near the first, as rigs blend them
        near = turned("target%d_1" % index, 0, holder, order)
        first = cmds.getAttr(targets[0] + ".rotate")[0]
        cmds.setAttr(near + ".rotate", *[a + b for a, b in zip(first, spread(40))])
        targets.append(near)
    made = kind(*(targets + [driven]), maintainOffset=index % 4 >= 2)[0]
    if len(targets) == 2:
        aliases = kind(made, query=True, weightAliasList=True)
        cmds.setAttr(made + "." + aliases[1], round(fixed.uniform(0.2, 2.0), 2))
    # Maya stores the rotation it gave last once it has given one
    cmds.getAttr(driven + ".rotate")
save("constraints")

# prop: a file made to be referenced, with a hierarchy, added attributes, a
# curve, a shader, a set and a reference of its own
cmds.file(new=True, force=True)
root = cmds.createNode("transform", name="root")
ctl = cmds.createNode("transform", name="ctl", parent=root)
tip = cmds.createNode("transform", name="tip", parent=ctl)
cmds.setAttr(ctl + ".translate", 0, 2, 0)
cmds.setAttr(tip + ".translate", 1, 0, 0)
cmds.addAttr(ctl, longName="size", attributeType="double", keyable=True)
cmds.addAttr(
    ctl, longName="mode", attributeType="enum", enumName="off:on", keyable=True
)
cmds.addAttr(ctl, longName="label", dataType="string")
cmds.setAttr(ctl + ".size", 1.5)
cmds.setAttr(ctl + ".label", "low", type="string")
cmds.connectAttr(ctl + ".size", tip + ".scaleX")
crate = cmds.polyCube(name="crate", constructionHistory=False)[0]
crate = cmds.parent(crate, ctl)[0]
cmds.setKeyframe(crate + ".rotateZ", time=1, value=0)
cmds.setKeyframe(crate + ".rotateZ", time=10, value=90)
paint = cmds.shadingNode("lambert", asShader=True, name="paint")
cmds.setAttr(paint + ".color", 0.25, 0.5, 0.75, type="double3")
group = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name="paintSG")
cmds.connectAttr(paint + ".outColor", group + ".surfaceShader")
cmds.sets(crate, edit=True, forceElement=group)
cmds.sets(ctl, tip, name="picks")
cmds.file("$PY_MAYA_SAMPLES/ref_child.mb", reference=True, namespace="in")
cmds.setAttr("in:refCube.translateX", 4)
cmds.connectAttr(ctl + ".size", "in:refCube.scaleY")
save("prop")

# stage: references of both formats of prop with an edit of each kind made
# from here, values, connections both ways, a constraint, parents and members
cmds.file(new=True, force=True)
cmds.file("$PY_MAYA_SAMPLES/prop.ma", reference=True, namespace="a")
cmds.file("$PY_MAYA_SAMPLES/prop.mb", reference=True, namespace="b")
lamp = cmds.spaceLocator(name="lamp")[0]
cmds.setAttr(lamp + ".rotate", 10, 20, 30)
shelf = cmds.createNode("transform", name="shelf")
cmds.setAttr(shelf + ".translateX", 5)
floor = cmds.createNode("transform", name="floor")
extra = cmds.createNode("transform", name="extra")
cmds.setAttr("a:ctl.translate", 3, 1, 0)
cmds.setAttr("a:ctl.size", 2)
cmds.setAttr("a:ctl.label", "high", type="string")
cmds.setAttr("a:in:refCube.translateY", 5)
cmds.setAttr("b:ctl.scaleX", lock=True)
cmds.addAttr("a:tip", longName="note", attributeType="double", defaultValue=7)
cmds.connectAttr("a:ctl.translate", lamp + ".translate")
cmds.connectAttr(lamp + ".rotate", "a:tip.rotate")
cmds.connectAttr("a:ctl.size", "b:ctl.size")
cmds.disconnectAttr("b:ctl.size", "b:tip.scaleX")
cmds.pointConstraint("b:ctl", floor, name="floorPoint")
cmds.setKeyframe("b:tip.translateY", time=1, value=0)
cmds.setKeyframe("b:tip.translateY", time=10, value=3)
cmds.parent(extra, "a:tip", relative=True)
cmds.parent("b:root", shelf)
cmds.sets("a:crate", floor, name="mine")
save("stage")

# modelling: meshes for the polygon commands, with what a change of their
# faces has to keep
cmds.file(new=True, force=True)
cmds.shadingNode("lambert", asShader=True, name="paint")
cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name="paintSG")
cmds.connectAttr("paint.outColor", "paintSG.surfaceShader")
once = {"constructionHistory": False}
# Quads with a border, two materials and a transform that is moved
cmds.polyPlane(name="grid", width=4, height=3, sx=4, sy=3, **once)
cmds.setAttr("grid.translate", 1, 2, 3)
cmds.setAttr("grid.rotate", 0, 30, 0)
cmds.sets("grid.f[4:7]", edit=True, forceElement="paintSG")
# Two UV sets, two colour sets, creases, locked normals, soft and hard edges
cmds.polyCube(name="box", sx=2, **once)
cmds.polyUVSet("box", create=True, uvSet="second")
cmds.polyUVSet("box", copy=True, uvSet="map1", newUVSet="second")
cmds.polyUVSet("box", currentUVSet=True, uvSet="second")
cmds.polyEditUV("box.map[0:5]", uValue=0.25, vValue=0.5)
cmds.polyUVSet("box", currentUVSet=True, uvSet="map1")
cmds.polyColorSet("box", create=True, colorSet="tint", representation="RGBA")
cmds.polyColorPerVertex("box.vtx[0:4]", rgb=(1, 0.5, 0), alpha=0.5)
cmds.polyColorSet("box", create=True, colorSet="mask", representation="RGB")
cmds.polyColorPerVertex("box.vtxFace[2][0]", "box.vtxFace[7][2]", rgb=(0, 0.25, 1))
cmds.polySoftEdge("box.e[0:7]", angle=180, **once)
cmds.polyCrease("box.e[3]", value=2.5)
cmds.polyCrease("box.vtx[7]", vertexValue=1.5)
cmds.polyNormalPerVertex("box.vtx[0:1]", xyz=(0, 1, 0))
cmds.setAttr("box.translateX", -4)
cmds.delete("box", constructionHistory=True)
# The same names of sets on a mesh a parent mirrors
holder = cmds.createNode("transform", name="holder")
cmds.setAttr("holder.scale", -1, 2, 1)
cmds.setAttr("holder.translateZ", 5)
cmds.polyPlane(name="mirrored", width=2, height=1, sx=2, sy=1, **once)
cmds.parent("mirrored", "holder", relative=True)
cmds.polyUVSet("mirrored", create=True, uvSet="third")
cmds.polyUVSet("mirrored", copy=True, uvSet="map1", newUVSet="third")
cmds.polyColorSet("mirrored", create=True, colorSet="tint", representation="RGB")
cmds.polyColorPerVertex("mirrored.vtx[1:2]", rgb=(0.5, 0.5, 0))
cmds.delete("mirrored", constructionHistory=True)
# Three shells, a hidden face and materials per shell
cmds.polyCube(name="partA", **once)
cmds.polyPlane(name="partB", sx=2, sy=1, **once)
cmds.move(3, 0, 0, "partB")
cmds.polyPlane(name="partC", sx=1, sy=2, **once)
cmds.move(0, 0, 4, "partC")
cmds.polyUnite("partA", "partB", "partC", name="pieces", **once)
cmds.move(1, 1, 1, "pieces")
cmds.rotate(0, 45, 0, "pieces")
cmds.sets("pieces.f[2]", "pieces.f[6:7]", edit=True, forceElement="paintSG")
cmds.polyHole("pieces.f[1]", assignHole=True)
cmds.delete("pieces", constructionHistory=True)
# A concave face, triangles and a face with a hole in it
corners = [(0, 0, 0), (3, 0, 0), (3, 0, 3), (1.5, 0, 1), (0, 0, 3)]
cmds.polyCreateFacet(name="odd", point=corners, texture=1, **once)
cmds.polyAppend("odd", append=[1, (5, 0.5, 1.5)], texture=1, **once)
cmds.polyAppend("odd", append=[5, (5, 0.5, -2), (3.5, 0, -2)], texture=1, **once)
corners = [(6, 0, 0), (10, 0, 0), (10, 0, 4), (6, 0, 4), ()]
corners += [(7, 0, 1), (7, 0, 2), (8, 0, 2), (8, 0, 1)]
cmds.polyCreateFacet(name="holed", point=corners, texture=1, **once)
# Two faces side by side that share no vertex
cmds.polyPlane(name="left", sx=1, sy=1, **once)
cmds.polyPlane(name="right", sx=1, sy=1, **once)
cmds.move(1, 0, 0, "right")
cmds.polyUnite("left", "right", name="seam", **once)
# Loops that close, poles, and a mesh with nothing but its faces
cmds.polyCylinder(name="tube", sx=6, sy=3, sz=0, radius=1, height=3, **once)
cmds.polyDelFacet("tube.f[18:19]", **once)
cmds.polySphere(name="ball", sx=6, sy=4, **once)
cmds.polyCube(name="crate", **once)
cmds.sets("crate", edit=True, forceElement="paintSG")
cmds.select(clear=True)
save("modelling")


# Maya's own renames of the scenes above: what py_maya_scene's renames must match
def save_renamed(source, renames, name):
    cmds.file(os.path.join(OUT, source), open=True, force=True)
    for old, new in renames:
        cmds.rename(old, new)
    save(name)


save_renamed("names.mb", [("|grpA", "grpRenamed")], "names_renamed")
save_renamed(
    "instances.mb", [("hero", "villain"), ("copies", "doubles")], "instances_renamed"
)
save_renamed("names.mb", [("|grpA|cube", "grpB")], "names_clash")
save_renamed(
    "refedits.mb",
    [("localGrp", "renamedGrp"), ("localLoc", "renamedLoc")],
    "refedits_renamed",
)
save_renamed(
    "underworld.mb",
    [("|a|planeShape", "planeA"), ("|b|planeShape->|curve1", "curveB")],
    "underworld_renamed",
)
cmds.file(os.path.join(OUT, "rename_probe.mb"), open=True, force=True)
for old, new in [
    ("|root|a", "x"),
    ("box", "crate"),
    ("ball", "sphere"),
    ("tex1", "texRenamed"),
    ("cacheParent", "cacheGrp"),
]:
    cmds.rename(old, new)
set_path("texRenamed", "fileTextureName", "Q:/probe/new_tex.exr")
save("rename_probe_renamed")

log.write("maya %s\nDONE\n" % cmds.about(version=True))
log.close()
maya.standalone.uninitialize()
sys.exit(0)
