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
