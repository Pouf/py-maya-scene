from __future__ import annotations

import json
import math
import os
import re
import tempfile
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest

import py_maya_scene
from py_maya_scene.binary import geometry as geo
from py_maya_scene.commands import nurbs, polygons, references
from py_maya_scene.commands.geometry import topology
from py_maya_scene.data.command_flags import COMMAND_FLAGS, FLAG_ARGUMENTS

SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "models"
# Maya's answers to query commands (`dump_commands.py`), one file per scene
COMMAND_FILES = sorted(SAMPLES.glob("*/*.commands.json"))
FORMATS = ["mb", "ma"]
# Default nodes of the Arnold plugin, which Maya adds to a scene that
# requires it. No file holds them, so the calls that name them are left out
PLUGIN_NODES = re.compile(r"defaultArnold(RenderOptions|Filter|Driver|DisplayDriver)")
# The element a `-nextAvailable` connection takes on this list depends on
# what the Maya session did before, so any element is taken for the same
SESSION_PLUG = re.compile(r"defaultShaderList1\.shaders\[[0-9]+\]")
# The flags of `referenceQuery` that list the edits of a reference
LISTED_EDITS = ("editStrings", "editNodes", "editAttrs")
# Maya lists the members of a set in an order files do not give, and files in
# one of its own. The connections an edit makes have the order of the session
UNORDERED = (
    "listConnections",
    "connectionInfo",
    "sets",
    "editDisplayLayerMembers",
    "listHistory",
    "filePathEditor",
    "uvLink",
)
# Maya gives the data type of an added compound twice in a `.mb` file, once
# in a `.ma` one
DOUBLED = '"TdataCompound", "TdataCompound"'
# An attribute the gpuCache plugin adds to its node and shows in the channel
# box, which the `addAttr` of the file does not tell
PLUGIN_STATE = re.compile(r'"cacheStartFrame".*"channelBox"')


def _id(path: Path) -> str:
    return path.relative_to(SAMPLES).as_posix()


def _calls(path: Path, extension: str) -> list[dict[str, Any]]:
    """The calls Maya answered for the scene's file of that format."""
    calls = []
    for call in json.loads(path.read_text(encoding="ascii")):
        if "formats" in call:
            call = dict(call["formats"][extension], by_format=True)
        calls.append(call)
    return calls


def _scene_file(path: Path, extension: str) -> Path:
    return path.with_name(path.name.replace(".commands.json", f".{extension}"))


def test_every_scene_has_answers() -> None:
    scenes = []
    for version in ("maya2022", "maya2025"):
        scenes += sorted(p.with_suffix("") for p in (SAMPLES / version).glob("*.mb"))
    assert len(scenes) == 64
    answered = [
        p.with_name(p.name.replace(".commands.json", "")) for p in COMMAND_FILES
    ]
    assert answered == scenes


@pytest.mark.parametrize("path", COMMAND_FILES, ids=_id)
@pytest.mark.parametrize("extension", FORMATS)
def test_calls_use_known_long_flags(path: Path, extension: str) -> None:
    for call in _calls(path, extension):
        long_names = set(COMMAND_FLAGS[call["command"]].values())
        assert set(call["flags"]) <= long_names, call
        assert ("result" in call) != ("error" in call), call


@pytest.mark.parametrize("path", COMMAND_FILES, ids=_id)
@pytest.mark.parametrize("extension", FORMATS)
def test_answers_agree_with_the_scene_dump(path: Path, extension: str) -> None:
    """`ls -long` lists the nodes `dump_scene.py` recorded for the same file."""
    scene_file = _scene_file(path, extension)
    truth = json.loads(
        scene_file.with_name(scene_file.name + ".json").read_text(encoding="ascii")
    )
    listed = []
    for call in _calls(path, extension):
        if (
            call["command"] == "ls"
            and not call["args"]
            and call["flags"] == {"long": True}
        ):
            listed = call["result"]
    assert listed == [node["name"] for node in truth["nodes"]]


def _flags(call: dict[str, Any]) -> dict[str, Any]:
    """The flags of a call, with the tuples Maya wants for ranges, which JSON
    holds as lists."""
    arguments = FLAG_ARGUMENTS.get(call["command"], {})
    flags = dict(call["flags"])
    for flag, value in flags.items():
        if "Range" in arguments.get(flag, "") and isinstance(value, list):
            if value and isinstance(value[0], list):
                flags[flag] = [tuple(one) for one in value]
            else:
                flags[flag] = tuple(value)
    return flags


def _unexpanded(text: str) -> str:
    return text.replace(os.environ["PY_MAYA_EXPORTS"], "$PY_MAYA_EXPORTS")


def _answer(scene: py_maya_scene.Scene, call: dict[str, Any]) -> tuple[str, Any]:
    """What `scene.cmds` answers the call: its result, the class and the text
    of what it raises, or `todo` for a command or a flag not handled yet."""
    method = getattr(scene.cmds, call["command"], None)
    if method is None:
        return "todo", None
    flags = _flags(call)
    files = call["command"] == "deformerWeights" and "path" in flags
    if files:
        # The one command that takes no variable in a path
        flags["path"] = os.path.expandvars(flags["path"])
    try:
        got = method(*call["args"], **flags)
        return "result", _unexpanded(got) if files else got
    except NotImplementedError:
        return "todo", None
    except (RuntimeError, ValueError, TypeError) as error:
        text = _unexpanded(str(error)) if files else str(error)
        return "error", [type(error).__name__, text]


def _groups(values: list[Any], size: int) -> list[str]:
    """The values `size` by `size`, sorted, to compare whatever the order."""
    groups = [values[index : index + size] for index in range(0, len(values), size)]
    return sorted(json.dumps(group) for group in groups)


def _is_set(scene: py_maya_scene.Scene, name: str) -> bool:
    try:
        return bool(scene.cmds.ls(name, type="objectSet"))
    except (NotImplementedError, TypeError, RuntimeError, ValueError):
        return False


def _of_set(scene: py_maya_scene.Scene, call: dict[str, Any]) -> bool:
    """Whether the call lists the relatives of a set, which Maya takes for
    its members, in an order files do not give."""
    args = call["args"]
    if call["command"] != "listRelatives" or not args:
        return False
    try:
        return bool(scene.cmds.ls(*args, type="objectSet"))
    except (NotImplementedError, TypeError, RuntimeError):
        return False


# Numbers Maya computes from several others, which may differ from ours in
# their last bits: matrices, places in the world and what moving a node sets
COMPUTED = re.compile(r"atrix\b|atrix\[|\.minMax")
# The points of curves, surfaces and lattices
POINTS = re.compile(r"\.(cv|ep|cp|pt|controlPoints)\[")
# Nodes of Maya's session that patterns find too and no file holds
HIDDEN = re.compile(r"\w+Filter\d*|selectionListOperator\d+|internal_\w+Shader")
# The plugs a constraint drives, computed too in a scene that has some
DRIVEN = re.compile(r"\.(translate|rotate|scale)[XYZ]?\"")
MOVING = (
    "move",
    "rotate",
    "scale",
    "xform",
    "parent",
    "matchTransform",
    "bakeResults",
    "lattice",
    "circle",
    "filterCurve",
)
ZERO = re.compile(r"-0\.0(?![0-9e])")
# Weights, times and sizes Maya works out in another order of operations
WEIGHING = ("skinPercent", "skinCluster", "expression", "shot", "imagePlane")


def _moving(call: dict[str, Any]) -> bool:
    """Whether a call places nodes or keys from computed numbers, which
    Maya rounds otherwise."""
    flags = call["flags"]
    if call["command"] == "setKeyframe" and flags.get("value") is None:
        return True
    if call["command"] == "joint" and flags.get("edit"):
        return True
    return call["command"] in MOVING or bool(
        flags.get("insert")
        or flags.get("orientJoint")
        or flags.get("option") == "curve"
    )


def _tweaking(call: dict[str, Any]) -> bool:
    """Whether a call moves vertices of a mesh, whose tweaks a scene in
    another unit than centimetres rounds otherwise."""
    if call["command"] == "scale" and call["flags"].get("worldSpace"):
        # Scales the vertices under the nodes named
        return True
    if call["command"] not in ("move", "rotate", "scale"):
        return False
    return any(isinstance(word, str) and ".vtx[" in word for word in call["args"])


# Numbers Maya computes from the points of meshes, which it holds as 32 bit
# floats, from the UVs a `.ma` writes with fewer digits, tangent angles and
# lengths, which it adds up from pieces
SINGLE = (
    "polyNormalPerVertex",
    "pointPosition",
    "polyEvaluate",
    "exactWorldBoundingBox",
    "keyTangent",
    "arclen",
)


def _close(want: Any, got: Any, tolerance: float = 1e-9) -> bool:
    if isinstance(got, tuple):
        got = list(got)
    if isinstance(want, list) and isinstance(got, list):
        return len(want) == len(got) and all(
            _close(a, b, tolerance) for a, b in zip(want, got)
        )
    if isinstance(want, float) and isinstance(got, (float, int)):
        return math.isclose(want, got, rel_tol=tolerance, abs_tol=tolerance * 10)
    return json.dumps(want, sort_keys=True) == json.dumps(got, sort_keys=True)


def _tolerance(call: dict[str, Any]) -> float:
    if call["command"] in SINGLE or call["flags"].get("boundingBox"):
        # Areas add up the rounding of every face
        return 1e-5
    return 1e-9


def _constrained(scene: py_maya_scene.Scene) -> bool:
    return bool(scene.cmds.ls(type="constraint"))


def _given(call: dict[str, Any], constrained: bool) -> float:
    """The tolerance for what a constraint gives a node of a scene with
    constraints."""
    if constrained and call["command"] == "getAttr":
        if DRIVEN.search(json.dumps(call["args"])):
            return 1e-9
    return 0.0


def _computed(call: dict[str, Any]) -> bool:
    if call["command"] in ("xform", "joint", "objectCenter", "pointOnSurface") + SINGLE:
        return True
    if call["flags"].get("eval") or call["flags"].get("time") is not None:
        # Values of curves between keys
        return True
    words = json.dumps(call["args"])
    return call["command"] == "getAttr" and bool(
        COMPUTED.search(words) or POINTS.search(words)
    )


# Histories cut by levels that follow the order Maya made the connections in,
# which no file holds
CUT_HISTORIES = {
    ("leader", "allConnections future levels"),
    ("orientTo", "allConnections levels"),
    ("aimAt", "future levels"),
    ("bindPose1", "allConnections levels"),
    ("chained", "allConnections levels"),
    ("mixedSet", "allConnections levels"),
    ("picked", "allConnections levels"),
}


def _cut_history(call: dict[str, Any]) -> bool:
    if call["command"] != "listHistory" or not call["args"]:
        return False
    name = str(call["args"][0]).rpartition("|")[2]
    return (name, " ".join(sorted(call["flags"]))) in CUT_HISTORIES


SAMPLES_VARIABLE = "$PY_MAYA_SAMPLES"
# Maya goes on with where it stopped reading a name, and names any member of
# a set given in place of a layer
TOLD_IN_PART = ("Syntax error: ", " is not a display layer.")


def _any_order(call: dict[str, Any]) -> bool:
    """Whether Maya answers in an order of its own for a file just read."""
    if call["command"] == "listHistory":
        return bool(call["flags"].get("allConnections"))
    if "defaultColorMgtGlobals" in json.dumps(call["args"]):
        # Maya connects the textures to it itself
        return True
    if call["command"] in ("listConnections", "connectionInfo"):
        return bool(call["flags"].get("skipConversionNodes"))
    return call["command"] in ("sets", "filePathEditor")


def _agrees(
    call: dict[str, Any],
    kind: str,
    got: Any,
    folder: str,
    unordered: bool = False,
    close: float = 0.0,
    edited: bool = True,
) -> bool:
    if "error" in call:
        wanted = [call["error"][0], call["error"][1].replace(SAMPLES_VARIABLE, folder)]
        if kind != "error" or got[0] != wanted[0]:
            return False
        for text in TOLD_IN_PART:
            if text in wanted[1]:
                return text in got[1]
        return got[1].strip() == wanted[1].strip()
    if kind != "result":
        return False
    if _cut_history(call):
        return True
    if "NaN" in json.dumps(call["result"]):
        # Maya 2022 gives what the memory held for a hue out of range
        return True
    # Paths are stored with the variable Maya saved them with, or shown whole
    text = json.dumps(call["result"]).replace("$PY_MAYA_SAMPLES", folder)
    want = json.loads(SESSION_PLUG.sub("*", text))
    got = json.dumps(got).replace("$PY_MAYA_SAMPLES", folder)
    got = json.loads(SESSION_PLUG.sub("*", got))
    session = call["command"] == "listHistory" or call["flags"].get("selection")
    if call["command"] in ("ls", "listHistory") and session and want:
        want = [name for name in want if not HIDDEN.fullmatch(str(name))]
    if call["command"] == "evaluationManager" and isinstance(want, list):
        # The rest tells whether the session evaluated something before
        want, got = want[:1], got[:1]
    if call["command"] == "referenceQuery":
        # Maya goes by the first connection each plug had in the session
        unordered = any(call["flags"].get(flag) for flag in LISTED_EDITS)
    paired = call["flags"].get("connections") or call["flags"].get("withAttribute")
    if call["command"] in UNORDERED:
        unordered = unordered or edited or _any_order(call)
    if unordered and isinstance(want, list) and isinstance(got, list):
        size = 2 if paired else 1
        return _groups(got, size) == _groups(want, size)
    if close or _computed(call):
        return _close(want, got, max(close, _tolerance(call)))
    # As text, so that a whole number does not pass for a decimal one. The
    # sign of a zero Maya computes follows its order of operations
    texts = [json.dumps(answer, sort_keys=True) for answer in (got, want)]
    return ZERO.sub("0.0", texts[0]) == ZERO.sub("0.0", texts[1])


@lru_cache(maxsize=None)
def _replay(path: Path, extension: str) -> tuple[Counter[str], list[str]]:
    """Replay Maya's calls on the scene: how many agree, are left out or are
    not handled yet, and the calls answered otherwise."""
    scene = py_maya_scene.parse(_scene_file(path, extension), load_references=False)
    folder = path.parent.resolve().as_posix()
    counts: Counter[str] = Counter()
    different = []
    calls = _calls(path, extension)
    # The variable Maya had while it saved and read the fixtures
    before = os.environ.get("PY_MAYA_SAMPLES")
    os.environ["PY_MAYA_SAMPLES"] = folder
    try:
        _replay_calls(scene, folder, calls, counts, different)
    finally:
        if before is None:
            del os.environ["PY_MAYA_SAMPLES"]
        else:
            os.environ["PY_MAYA_SAMPLES"] = before
    return counts, different


READ_STATE = re.compile(r'"((face|vertex|edge|uv)Component|currentColorSet)"')


def _replay_calls(
    scene: py_maya_scene.Scene,
    folder: str,
    calls: list[dict[str, Any]],
    counts: Counter[str],
    different: list[str],
) -> None:
    listed: set[str] = set()
    constrained = _constrained(scene)
    for call in calls:
        if (
            call["command"] == "ls"
            and not call["args"]
            and set(call["flags"]) <= {"long"}
        ):
            listed.update(call["result"])
    for call in calls:
        text = json.dumps(call)
        if PLUGIN_NODES.search(text) or SESSION_PLUG.search(json.dumps(call["args"])):
            counts["left out"] += 1
            continue
        if PLUGIN_STATE.search(text) or DOUBLED in text:
            counts["left out"] += 1
            continue
        if call["command"] == "listAttr" and '".weight"' in text:
            # Maya 2025 lists the aliased weights of a blend shape as `.weight`
            counts["left out"] += 1
            continue
        if call.get("by_format") and READ_STATE.search(text):
            # Maya counts what it selected while it read one of the files,
            # and reads a `.ma` current colour set before the sets it names
            counts["left out"] += 1
            continue
        call = json.loads(text.replace("$PY_MAYA_SAMPLES", folder))
        if call["command"] == "ls" and "*" in json.dumps(call["args"]):
            # A wildcard also finds the nodes Maya hides from a plain `ls`,
            # its object filters, which no file holds
            call["result"] = [name for name in call["result"] if name in listed]
        kind, got = _answer(scene, call)
        if kind == "todo":
            counts["todo"] += 1
        elif _agrees(
            call,
            kind,
            got,
            folder,
            _of_set(scene, call),
            _given(call, constrained),
            edited=False,
        ):
            counts["same"] += 1
        else:
            different.append(f"{text[:300]} gave {kind} {json.dumps(got)[:300]}")


@pytest.mark.parametrize("path", COMMAND_FILES, ids=_id)
@pytest.mark.parametrize("extension", FORMATS)
def test_commands_answer_like_maya(path: Path, extension: str) -> None:
    """Every call `scene.cmds` handles gives what Maya gave for the same file."""
    _, different = _replay(path, extension)
    assert different == []


def test_commands_are_answered() -> None:
    """How many of Maya's calls `scene.cmds` answers, so that a command
    cannot stop answering unseen."""
    counts: Counter[str] = Counter()
    for path in COMMAND_FILES:
        for extension in FORMATS:
            counts.update(_replay(path, extension)[0])
    assert counts["same"] > 110000
    assert counts["left out"] < 4200


# Numbers a file stores for `setAttr` edits, and what `referenceQuery
# -editStrings` showed for them in Maya 2025
EDIT_NUMBERS = [
    ("5", "5"),
    ("-0.1", "-0.1"),
    ("1234567.89100000006146729", "1234567.891"),
    ("12345678.9", "12345678.9"),
    ("123456.7890123", "123456.789012"),
    ("100000.5", "100000.5"),
    ("33.33333333299999879", "33.333333"),
    ("-33.3333333333", "-33.333333"),
    ("3.0000001", "3"),
    ("0.9999999", "1"),
    ("0.99999949", "0.999999"),
    ("0.66333335999999998", "0.663333"),
    ("0.5000005", "0.5"),
    ("0.33000001000000001", "0.33"),
    ("0.0123456789", "0.0123457"),
    ("0.000123456789", "0.000123457"),
    ("9.999e-05", "9.999e-05"),
    ("1.2345677999999999e-05", "1.23457e-05"),
    ("2.5e-07", "2.5e-07"),
]


@pytest.mark.parametrize(("stored", "shown"), EDIT_NUMBERS)
def test_edit_numbers_show_like_maya(stored: str, shown: str) -> None:
    arguments = f' -type "double3" {stored} 0 0'
    wanted = f' -type "double3" {shown} 0 0'
    assert references._VALUE.sub(references._number, arguments) == wanted


def test_edit_strings_keep_their_numbers() -> None:
    arguments = ' -type "string" "0.33000001 of \\"1.50\\" 2e5"'
    assert references._VALUE.sub(references._number, arguments) == arguments


# The owner's edits in the first section, as production files have them, a
# connection whose placeholder the file connects to nothing, and an edit on
# a reference of the referenced file
FIRST_SECTION = b"""//Maya ASCII 2022 scene
requires maya "2022";
file -rdi 1 -ns "r" -rfn "rRN" -typ "mayaBinary" "C:/shots/child.mb";
file -r -ns "r" -dr 1 -rfn "rRN" -typ "mayaBinary" "C:/shots/child.mb";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "grp";
createNode transform -n "loc";
createNode reference -n "rRN";
\tsetAttr ".ed" -type "dataReferenceEdits"
\t\t"rRN"
\t\t"r:nestedRN" 0
\t\t"rRN" 3
\t\t0 "|r:cube" "|grp" "-s -r "
\t\t5 3 "rRN" "|grp|r:cube.translate" "rRN.placeHolderList[1]" ""
\t\t5 4 "rRN" "|grp|r:cube.rotate" "rRN.placeHolderList[2]" ""
\t\t"r:nestedRN" 1
\t\t2 "|grp|r:cube|r:n:ball" "visibility" " 0";
connectAttr "loc.r" "rRN.phl[2]";
"""


def test_edits_listed_like_maya(tmp_path: Path) -> None:
    """Checked on production files in Maya 2022, which the fixtures do not cover."""
    path = tmp_path / "first_section.ma"
    path.write_bytes(FIRST_SECTION)
    cmds = py_maya_scene.parse(path).cmds
    assert cmds.referenceQuery("rRN", editStrings=True) == [
        'parent -s -r "|r:cube" "|grp"',
        'connectAttr "|loc.rotate" "|grp|r:cube.rotate"',
    ]
    assert cmds.referenceQuery("rRN", editNodes=True) == [
        "|r:cube",
        "|grp",
        "|loc",
        "|grp|r:cube",
    ]
    assert cmds.referenceQuery("rRN", editAttrs=True) == ["rotate", "rotate"]


@pytest.mark.parametrize(
    ("version", "known"), [("2022", False), ("2024", False), ("2025", True)]
)
def test_attribute_query_takes_parents_from_2025(
    version: str, known: bool, tmp_path: Path
) -> None:
    """Maya 2025 knows an attribute by a name with its parents, Maya 2022
    does not. Maya 2023 and 2024 were not measured and go by Maya 2022."""
    path = tmp_path / "names.ma"
    text = (
        f"//Maya ASCII {version} scene\n"
        f'requires maya "{version}";\n'
        'createNode transform -n "box";\n'
        'createNode mesh -n "boxShape" -p "box";\n'
    )
    path.write_bytes(text.encode("ascii"))
    cmds = py_maya_scene.parse(path).cmds
    name = "colorSet.representation"
    assert cmds.attributeQuery(name, node="boxShape", exists=True) is known
    assert cmds.attributeQuery("representation", node="boxShape", exists=True)


CURVES = b"""//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "box";
createNode animCurveTA -n "box_rotateX";
\tsetAttr ".roti" 3;
\tsetAttr -s 2 ".ktv[0:1]"  1 0 24 10;
createNode animCurveTL -n "box_translateY";
\tsetAttr ".tan" 18;
\tsetAttr -s 2 ".ktv[0:1]"  1 0 4 10;
createNode animCurveTL -n "box_translateZ";
\tsetAttr ".tan" 18;
\tsetAttr -s 2 ".ktv[0:1]"  1 3 4 10;
select -ne :time1;
\tsetAttr ".o" 12;
connectAttr "box_rotateX.o" "box.rx";
connectAttr "box.tz" "box_translateY.i";
connectAttr "box_translateY.o" "box.ty";
connectAttr "box_translateZ.o" "box.tz";
"""


def test_animation_curves_refuse_what_they_do_not_evaluate(tmp_path: Path) -> None:
    """Quaternion rotation curves, and a curve of time whose input comes
    from a connection."""
    path = tmp_path / "curves.ma"
    path.write_bytes(CURVES)
    cmds = py_maya_scene.parse(path).cmds
    with pytest.raises(NotImplementedError, match="quaternion"):
        cmds.getAttr("box.rotateX")
    with pytest.raises(NotImplementedError, match="Maya computes it"):
        cmds.getAttr("box.translateY")
    assert cmds.getAttr("box.translateZ") == 10.0


# What Maya does with edit commands (`dump_edits.py`), one file per scene
EDIT_FILES = sorted(SAMPLES.glob("*/*.edits.json"))
# The cases `scene.cmds` refuses, by scene. A plug an animation curve drives
# keeps a value only until Maya reads the curve, arrays and matrices have no
# setter yet, a default node the file does not name has no record to hold a
# value, and Maya does not save the lock of a default node. A connection
# between units needs a conversion node, which no command makes yet, Maya
# takes one of the nodes of a shared name, and a plug Maya computes gives no
# value to keep or to ask. `addAttr -edit` is not handled yet. Maya makes an
# `unknown` node of a type it lacks, and a node under a shape. A delete that
# takes a constraint or the history of a shape along leaves values and a
# shape Maya computed, and Maya puts a connection in place of a deleted
# conversion node. `parent` takes a set for its members, keeps the place of
# a node under a moved parent by changing its values, and makes instances.
# `setKeyframe -insert` fixes the tangents around the new key its own way, and
# so does a weight given to one tangent of a locked key for the other one
# Cases Maya 2022 answers from its session, where it keeps the tangent of
# a key that becomes the first after `cutKey` until it reads the file again
SESSION_2022 = {
    "curves": [
        "cut with ranges as text",
        "cut the keys of the selection",
        # Maya 2022 gives a plug its place among the curves when it is locked
        "key a whole node with locked and hidden plugs",
        "set a driven key on a whole node with a locked plug",
    ],
}
REFUSED = {
    "curves": [
        "delete what drives a plug, a node with inputs",
        "delete what drives a plug, a keyed node",
        "key a plug driven through its compound",
        "cut a weighted curve by option",
        "cut and close the gap",
        "paste a part of a curve, scaled",
        "paste a part of a curve, fitted",
    ],
    "deps": [],
    "layers": [],
    "rig": [
        "scaleConstraint staged then turned 1",
        "scaleConstraint staged on two targets 1",
        "list an aliased multi with no multi flag",
        "disconnect a skinned mesh",
        "remove an influence with normalizeWeights 2",
    ],
    "flags": [],
    "points": [
        "create a colour set on a skinned mesh",
        "reorderDeformers bs ta cu",
        "an expression with a condition, b.tx = sqrt(a.tx > 1 ? 4 : 9);",
        "an expression with a condition, b.tx = abs(3); "
        "b.ty = abs(a.tx > 1 ? 4 : 9); b.tz = 5;",
        "an expression with a condition, float $i = 3.5; "
        "while ($i) { b.tx = b.tx + 1; $i = $i - 1; }",
        "instance then parent under a node",
        "instance a mesh with shaded faces",
        "instance then parent relative",
        "list an ordered selection with components",
        "parent a transform under a second one",
        "parent a shape twice under a transform",
        "remove an instance made of a transform",
        "reorder next to an instance",
        "smooth a curve for display",
        "delete the history of a driven cube",
        "freeze an instance",
        "freeze a rotation driven whole",
        "rotate vertices before and after their node",
        "add a parent to nodes of the world and of a group",
        "move UVs of a mesh with a creator",
        "scale vertices with history",
        "centers in the world",
        "values of matrix nodes",
        "values of quaternion nodes",
        "duplicate with the nodes above",
        "points through a delta mush scaled unevenly",
        "duplicate animated nodes with what drives them",
        "animate points",
        "duplicate a deformed lattice",
        "duplicate a lattice",
        "frozen deformed shapes",
        "move points of deformed shapes",
        "move points of a made curve",
        "cluster tweaked curves",
        "deform tweaked curves",
    ],
    "instances": [],
    "refedits": [
        "remove a connection edit",
    ],
    "refs_nested": [],
    "stage": [
        "move nodes between references and the scene",
        "import references in a namespace that is taken",
    ],
    "underworld": [
        "walk from a curve on a surface",
    ],
    "names": [
        "connect a name of two",
        "create an unknown type",
        "create under a shape",
        "parent a dg node",
        "parent under a dg node",
        "parent an instance",
        "turn relative names on",
        "turn relative names on in a namespace",
        "name the colour spaces",
        "name a colour space Maya lacks",
        "make sounds with no file",
        "leave a constraint no weight nor rest position",
    ],
    "queries": [
        "connect in a loop",
        "connect a compound to a number",
        "connect a message to a number",
        "expression on a missing object",
        "add a proxy of a compound",
        "deform a mesh with components in sets",
        "force faces and then their object into a shading group",
    ],
    "modelling": [
        "delete faces with colours and creases",
        "extrude edges of sets",
        "loft a curve with an end of no length",
        "reverse faces",
        "smooth creases",
        "smooth some faces",
    ],
    "transforms": [],
    "units": [
        "lock a default node",
        "matrix of a computed plug",
    ],
}
# Those refused in Maya 2022 only, which lacks the nodes
REFUSED_2022 = {"points": ["values of mathematics nodes"]}


ELEMENT = re.compile(r"\[[0-9]+\]")


def _read_again(call: dict[str, Any], got: Any) -> tuple[dict[str, Any], Any]:
    """A call and its answer as they compare once a file was read again
    after nodes were deleted, parented or reordered. A file lists its nodes in
    the order it creates them, which those change, and a connection made with
    `-nextAvailable` takes the first free element again."""
    want = call.get("result")
    if not isinstance(want, list) or not isinstance(got, list):
        return call, got
    if call["command"] == "ls" and not call["args"]:
        if "dagObjects" not in call["flags"]:
            return dict(call, result=sorted(want)), sorted(got)
    if call["command"] in UNORDERED:
        want = json.loads(ELEMENT.sub("[*]", json.dumps(want)))
        return dict(call, result=want), json.loads(ELEMENT.sub("[*]", json.dumps(got)))
    return call, got


LOOSE = (
    "cluster",
    "group",
    "lattice",
    "makeIdentity",
    "polyCreateFacet",
    "polyEditUV",
    "polyExtrudeEdge",
    "polyExtrudeFacet",
    "polyMoveVertex",
    "polySmooth",
    "polySphere",
    "polyUnite",
    "rebuildCurve",
)
# Constraints that aim by normals in 32 bit floats
AIMED = ("normalConstraint", "pointOnPolyConstraint", "tangentConstraint")


def _differing(
    scene: py_maya_scene.Scene,
    calls: list[dict[str, Any]],
    folder: str,
    stage: str,
    again: bool = False,
    edits: list[dict[str, Any]] | None = None,
) -> list[str] | None:
    """The calls `scene.cmds` answers otherwise than Maya, None when it does
    not handle one of them yet. `again` is for a file read again after nodes
    were deleted or parented, `edits` the edits made before the calls."""
    different = []
    made = (edits or []) + calls
    close = 0.0
    weighed = False
    for call in made:
        if call["command"] in WEIGHING and not call["flags"].get("query"):
            close = 1e-12
    if any(_moving(call) for call in made):
        close = 1e-9
    for call in made:
        loose = call["command"] in LOOSE
        if loose or _tweaking(call) or call["flags"].get("centerPivots"):
            # Pivots at the center of a box, the points of spheres and those of
            # frozen, moved or deformed shapes come from 32 bit float math Maya
            # rounds otherwise
            close = max(close, 1e-6)
        if call["command"] in AIMED:
            close = 1e-5
        if call["command"] == "skinCluster" and call["args"]:
            # So do weights by the distance to a joint
            weighed = weighed or not {"query", "edit"} & set(call["flags"])
        weighed = weighed or call["command"] == "copySkinWeights"
    # Selecting a set selects its members, in an order files do not give
    members = False
    for call in calls:
        if call["command"] == "select" and not call["flags"].get("noExpand"):
            members = members or any(
                _is_set(scene, name) for name in call["args"] if isinstance(name, str)
            )
    constrained = _constrained(scene) or any(
        call["command"].endswith("Constraint") for call in made
    )
    for call in calls:
        kind, got = _answer(scene, call)
        if kind == "todo":
            return None
        if again and kind == "result":
            call, got = _read_again(call, got)
        selected = members and call["flags"].get("selection")
        unordered = _of_set(scene, call) or bool(selected)
        near = max(close, _given(call, constrained))
        if call["command"] == "xform" and ".vtx[" in str(call["args"]):
            # Vertices deformers moved, 32 bit floats
            near = max(near, 1e-6)
        if weighed and call["command"] == "skinPercent":
            near = max(near, 1e-6)
        if not _agrees(call, kind, got, folder, unordered, near):
            text = json.dumps(call)[:300]
            different.append(f"{stage}: {text} gave {kind} {json.dumps(got)[:300]}")
    return different


def _statements(text: str, nodes: list[str]) -> dict[str, list[str]]:
    """The `addAttr` statements a `.ma` holds for each of the nodes."""
    found: dict[str, list[str]] = {}
    current = None
    for statement in text.split(";\n"):
        words = statement.split()
        if words[:1] in (["createNode"], ["select"]):
            name = words[-1].lstrip(":")
            if words[0] == "createNode":
                name = statement.split('-n "')[1].split('"')[0]
            current = name if name in nodes else None
            if current is not None:
                found.setdefault(current, [])
        elif words[:1] == ["addAttr"] and current is not None:
            found[current].append(" ".join(words))
    return found


# Queries that take the selection when given no node
SELECTING = ("listRelatives", "listConnections", "listAttr", "lockNode", "filterExpand")


# Cases whose answers Maya does not save, the values set on plugs a connection
# drives, which last until Maya computes them, the input a driven key loses,
# the numbers of the members of a set or a layer, which it gives again, that a plug of an
# unloaded reference drives another one, the place of a node among those of
# references, the copy numbers of a file referenced twice, and the components
# selected.
UNSAVED = {
    "filter curves with other keys selected",
    "filter a range of some curves",
    "count selected components with no flag",
    "select corners",
    "hide a node whose visibility is animated",
    "take a plug out of a layer",
    "take a rotation out of a layer",
    "take rotations out of a layer",
    "animated",
    "animated time",
    "move a driven node",
    "keyed",
    "hold a value over keys",
    "hold what move and xform give over keys",
    "hold a value over a constraint",
    "connect to the next element",
    "delete attributes that drive",
    "unload a reference",
    "set a referenced plug over its curve",
    "name nodes like the namespaces of references",
    "import a file in a group and keep its references",
    "reference a file twice and remove the first",
    'a skin, select("p.vtx[0]")',
    'reference edits, select("a:ctl")',
    'meshes with no fan, select("u")',
    'keys and names 51, select("a")',
    "constraints left with no target 53, "
    'scaleConstraint("g", "a"); setAttr("a_scaleConstraint1.gW0", 0)',
}


# The cases that set a value over a curve, held for the session only
OVER_CURVE = "a value over a curve"
# Commands after which Maya lists nodes in another order than a file does
RELISTING = ("delete", "parent", "group", "reorder", "file")


def _of_session(call: dict[str, Any]) -> bool:
    """Whether a query reads the selection, the undo queue, the locked
    names, the tangents of new keys, what is hilited, the preferences of
    its windows or the namespaces no node is in and the current one, which
    Maya does not save."""
    if call["command"] == "ls" and (
        call["flags"].get("selection") or call["flags"].get("orderedSelection")
    ):
        return True
    if call["command"] == "undoInfo":
        return True
    if call["command"] == "keyframe" and call["flags"].get("selected"):
        return True
    if call["command"] in ("polyEvaluate", "polyEditUV") and not call["args"]:
        return True
    if call["command"] == "polyEvaluate" and "Component" in str(call["flags"]):
        # The components selected
        return "boundingBoxComponent2d" not in call["flags"]
    if call["command"] == "referenceQuery" and call["flags"].get("namespace"):
        # That of an unloaded reference stays until the scene is closed
        return True
    if call["command"] == "keyTangent" and call["flags"].get("global"):
        return True
    if call["command"] in ("help", "displayPref", "displaySmoothness"):
        return True
    if call["command"] in ("evaluationManager", "cycleCheck"):
        return True
    if call["command"] == "ls" and call["flags"].get("hilite"):
        return True
    if call["command"] == "lockNode" and call["flags"].get("lockName"):
        return True
    if call["command"] in ("namespace", "namespaceInfo"):
        return True
    if call["command"] == "playbackOptions":
        # The range is saved, how it is played is not
        return bool({"by", "playbackSpeed", "maxPlaybackSpeed"} & set(call["flags"]))
    return call["command"] in SELECTING and not call["args"]


def _load_again(scene: py_maya_scene.Scene, again: py_maya_scene.Scene) -> None:
    """Load in a scene read again the references `scene` has loaded."""
    # A file lists each reference before those under it
    for reference in scene._own_storage().references():
        node = reference.node
        if not scene.cmds.objExists(node):
            # Under a reference that is not loaded
            continue
        if scene.cmds.referenceQuery(node, isLoaded=True):
            again.cmds.file(loadReference=node, loadReferenceDepth="topOnly")


# What Maya makes when it opens a file that lacks it
MADE = {f"|{name}" for name in ("persp", "top", "front", "side")}
MADE |= {f"{name}|{name[1:]}Shape" for name in MADE}
MADE |= {
    "defaultLayer",
    "defaultRenderLayer",
    "layerManager",
    "lightLinker1",
    "poseInterpolatorManager",
    "renderLayerManager",
    "shapeEditorManager",
}


def _of_part(
    part: py_maya_scene.Scene, queries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """What Maya was asked of a file it exported, without the nodes it made
    once it opened that file."""
    kept = []
    for call in queries:
        if call["command"] == "ls":
            names = []
            for name in call["result"]:
                if name not in MADE or part.cmds.objExists(name):
                    names.append(name)
            call = dict(call, result=names)
        kept.append(call)
    return kept


def _replay_edits(path: Path, extension: str) -> tuple[list[str], list[str]]:
    """Replay Maya's edit cases on the scene. Each runs the edits, then asks
    what Maya was asked of the edited scene, of the file it saves and of the
    file it converts to, and compares the `addAttr` statements of the `.ma`
    with Maya's. The cases not handled yet, and what differs."""
    folder = path.parent.resolve().as_posix()
    source = path.with_name(path.name.replace(".edits.json", f".{extension}"))
    targets = [extension, "ma" if extension == "mb" else "mb"]
    refused = []
    different = []
    before = os.environ.get("PY_MAYA_SAMPLES")
    os.environ["PY_MAYA_SAMPLES"] = folder
    try:
        with tempfile.TemporaryDirectory() as temp:
            os.environ["PY_MAYA_EXPORTS"] = temp
            skipped: list[str] = []
            if path.parent.name == "maya2022":
                skipped = SESSION_2022.get(path.name.replace(".edits.json", ""), [])
            for number, case in enumerate(json.loads(path.read_text(encoding="ascii"))):
                if case["name"] in skipped:
                    continue
                case = case["formats"][extension] if "formats" in case else case
                scene = py_maya_scene.parse(source, load_references=False)
                calls = case["edits"] + case["queries"]
                found = _differing(scene, calls, folder, case["name"])
                exported = case.get("exported")
                if found is not None and exported is not None:
                    part = py_maya_scene.parse(
                        os.path.expandvars(exported["file"]), load_references=False
                    )
                    stage = f"{case['name']}, the file exported"
                    queries = _of_part(part, exported["queries"])
                    other = _differing(
                        part, queries, folder, stage, True, case["edits"]
                    )
                    found += [f"{stage} is refused"] if other is None else other
                moved = False
                for call in case["edits"]:
                    moved = moved or call["command"] in RELISTING
                for target in targets:
                    if found is None:
                        break
                    saved = Path(temp) / f"{number}.{target}"
                    scene.save_as(saved)
                    again = py_maya_scene.parse(saved, load_references=False)
                    _load_again(scene, again)
                    stage = f"{case['name']}, saved as {target}"
                    queries = [q for q in case["queries"] if not _of_session(q)]
                    if case["name"] in UNSAVED or case["name"].startswith(OVER_CURVE):
                        queries = []
                    found += (
                        _differing(again, queries, folder, stage, moved, case["edits"])
                        or []
                    )
                    wanted = case.get("statements")
                    if target == "ma" and wanted is not None:
                        # The `addAttr` statements Maya wrote after the same edits
                        text = saved.read_text(encoding="latin-1")
                        written = _statements(text, list(wanted))
                        if written != wanted:
                            found.append(f"{stage}: {written} for {wanted}")
                if found is None:
                    refused.append(case["name"])
                else:
                    different += found
    finally:
        os.environ.pop("PY_MAYA_EXPORTS", None)
        if before is None:
            del os.environ["PY_MAYA_SAMPLES"]
        else:
            os.environ["PY_MAYA_SAMPLES"] = before
    return refused, different


@pytest.mark.parametrize("path", EDIT_FILES, ids=_id)
@pytest.mark.parametrize("extension", FORMATS)
def test_edits_answer_like_maya(path: Path, extension: str) -> None:
    """Every edit `scene.cmds` handles leaves the scene, the file it saves
    and the file it converts to answering what Maya answered after it."""
    refused, different = _replay_edits(path, extension)
    assert different == []
    scene = path.name.replace(".edits.json", "")
    expected = REFUSED[scene]
    if path.parent.name == "maya2022":
        expected = expected + REFUSED_2022.get(scene, [])
    assert sorted(refused) == sorted(expected)


@pytest.mark.parametrize("extension", FORMATS)
@pytest.mark.parametrize("name", ["refedits", "stage"])
@pytest.mark.parametrize("version", ["maya2022", "maya2025"])
def test_loading_references_is_no_edit(
    version: str,
    name: str,
    extension: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """References loaded one by one, as the file says, change no byte of it
    until something is edited. Setting the value a plug has makes an edit too."""
    monkeypatch.setenv("PY_MAYA_SAMPLES", (SAMPLES / version).as_posix())
    path = SAMPLES / version / f"{name}.{extension}"
    scene = py_maya_scene.parse(path, load_references=False)
    cmds = scene.cmds
    for reference in scene.references:
        cmds.file(loadReference=reference.node, loadReferenceDepth="all")
    joined = [n for n in scene.nodes if n.is_referenced and n.is_transform]
    assert joined
    cmds.listAttr(joined[0].path)
    scene.save_as(tmp_path / path.name)
    assert (tmp_path / path.name).read_bytes() == path.read_bytes()

    cmds.setAttr(f"{joined[0].path}.rotateOrder", 0)
    edited = tmp_path / f"edited.{extension}"
    scene.save_as(edited)
    names = set()
    for _, edits in py_maya_scene.parse(edited).reference_edits():
        names.update(edit.strings[1] for _, edit in edits.all_edits())
    assert "rotateOrder" in names


def test_file_info_keeps_its_escapes(tmp_path: Path) -> None:
    """Maya stores a `fileInfo` value with its escapes and answers it so.
    Maya 2025 wrote this statement for a value with a quote, a backslash, a
    line end, an accent and a tab. `.mb` holds the same text."""
    path = tmp_path / "info.ma"
    statement = 'fileInfo "note" "a\\"b\\\\c\\nd \xe9\\tend";\n'
    header = '//Maya ASCII 2025 scene\nrequires maya "2025";\n'
    path.write_bytes((header + statement).encode("latin-1"))
    scene = py_maya_scene.parse(path)
    stored = 'a\\"b\\\\c\\nd \xe9\\tend'
    assert scene.cmds.fileInfo("note", query=True) == [stored]
    scene.save_as(tmp_path / "info.mb")
    binary = py_maya_scene.parse(tmp_path / "info.mb")
    assert binary.cmds.fileInfo("note", query=True) == [stored]
    binary.save_as(tmp_path / "back.ma")
    assert statement.encode("latin-1") in (tmp_path / "back.ma").read_bytes()


def test_delete_drops_every_relationship(tmp_path: Path) -> None:
    """Deleting nodes drops each `relationship` that names them, also when
    two follow each other."""
    text = (SAMPLES / "maya2025" / "refedits.ma").read_text(encoding="latin-1")
    made = 'createNode shadingEngine -n "localSG";'
    text = text.replace(made, made.replace("localSG", "otherSG") + "\n" + made)
    link = 'relationship "link" ":lightLinker1" "localSG.message" ":defaultLightSet.message";'
    text = text.replace(link, link + "\n" + link.replace("localSG", "otherSG"))
    source = tmp_path / "sets.ma"
    source.write_text(text, encoding="latin-1")
    py_maya_scene.parse(source).save_as(tmp_path / "sets.mb")
    for name in ("sets.ma", "sets.mb"):
        scene = py_maya_scene.parse(tmp_path / name)
        scene.cmds.delete("localSG", "otherSG")
        scene.save_as(tmp_path / f"deleted_{name[-2:]}.ma")
        saved = (tmp_path / f"deleted_{name[-2:]}.ma").read_bytes()
        assert b"localSG" not in saved
        assert b"otherSG" not in saved


def test_created_node_takes_its_stored_children(tmp_path: Path) -> None:
    """A node made or moved where a parent the file lacks would be becomes
    the parent of the nodes the file stores under it."""
    text = (SAMPLES / "maya2025" / "units.ma").read_text(encoding="latin-1")
    at = text.index("createNode ")
    stored = (
        'createNode transform -n "kid" -p "missing";\n'
        '\trename -uid "11111111-2222-3333-4444-555555555555";\n'
        'createNode transform -n "kid2" -p "|grp|lone";\n'
        '\trename -uid "11111111-2222-3333-4444-555555555556";\n'
    )
    path = tmp_path / "dangling.ma"
    path.write_text(text[:at] + stored + text[at:], encoding="latin-1")
    for step in ("delete", "parent", "move"):
        cmds = py_maya_scene.parse(path).cmds
        cmds.ls(dagObjects=True)
        cmds.createNode("transform", name="missing")
        assert cmds.listRelatives("missing", children=True) == ["kid"]
        if step == "delete":
            cmds.delete("missing")
            assert not cmds.objExists("kid")
        elif step == "parent":
            cmds.createNode("transform", name="other")
            cmds.parent("kid", "other", relative=True)
            assert cmds.listRelatives("other", children=True) == ["kid"]
        else:
            cmds.createNode("transform", name="grp")
            cmds.createNode("transform", name="lone")
            assert cmds.listRelatives("lone", children=True) is None
            cmds.parent("lone", "grp", relative=True)
            assert cmds.listRelatives("lone", children=True) == ["kid2"]


def test_commands_follow_edits_of_the_model(tmp_path: Path) -> None:
    """Between commands, edits made through the model leave `scene.cmds`
    answering as the file saved after them does once read again."""
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma")
    calls = [
        ("ls", [], {"long": True}),
        ("ls", [], {"dagObjects": True, "long": True}),
        ("listRelatives", ["groupB"], {"allDescendents": True, "fullPath": True}),
        ("listConnections", ["cubeSet"], {"connections": True, "plugs": True}),
        ("listConnections", ["boxShape"], {"connections": True, "plugs": True}),
        ("getAttr", ["box.translateX"], {}),
        ("ls", ["box*"], {"long": True}),
    ]
    # Read the names and the connections before the edits
    scene.cmds.listConnections("cubeSet", connections=True, plugs=True)
    scene.node("|grpA|cube").rename("box")
    scene.node("box").attr("translateX").value = 3.0
    scene.replace_strings(lambda text: text.replace("grpB", "groupB"))
    scene.save_as(tmp_path / "edited.ma")
    again = py_maya_scene.parse(tmp_path / "edited.ma")
    for command, args, flags in calls:
        got = getattr(scene.cmds, command)(*args, **flags)
        assert got == getattr(again.cmds, command)(*args, **flags), command


def _keyed() -> py_maya_scene.Scene:
    """A scene whose node `n` has keys on `tx` and `ty`."""
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "units.ma")
    scene.cmds.createNode("transform", name="n")
    for plug in ("n.tx", "n.ty"):
        scene.cmds.setKeyframe(plug, time=1, value=1)
        scene.cmds.setKeyframe(plug, time=10, value=5)
    return scene


def test_a_curve_read_follows_its_edits() -> None:
    cmds = _keyed().cmds
    assert cmds.getAttr("n.tx", time=10) == 5.0
    assert cmds.getAttr("n.tx", time=1) == 1.0
    cmds.setKeyframe("n.tx", time=10, value=7)
    assert cmds.getAttr("n.tx", time=10) == 7.0
    cmds.cutKey("n.tx", time=(10, 10))
    assert cmds.getAttr("n.tx", time=10) == 1.0


def test_a_refused_key_command_sets_no_key() -> None:
    """The value of a plug whose curve has a driven time is refused, before
    the keys of the plugs named with it."""
    cmds = _keyed().cmds
    cmds.connectAttr("n.tz", "n_translateX.input")
    with pytest.raises(NotImplementedError):
        cmds.setKeyframe(["n.ty", "n.tx"], time=(3, 4, 5), value=9)
    for plug in ("n.tx", "n.ty"):
        assert cmds.keyframe(plug, query=True, timeChange=True) == [1.0, 10.0]


def test_a_key_that_is_no_number_sets_no_key() -> None:
    cmds = _keyed().cmds
    for plug in ("n.tx", "n.tz"):
        with pytest.raises(ValueError, match="nan"):
            cmds.setKeyframe(plug, time=(3, 4, 5), value=(1, float("nan"), 2))
    assert cmds.keyframe("n.tx", query=True, timeChange=True) == [1.0, 10.0]
    assert cmds.keyframe("n.tz", query=True, timeChange=True) is None


# Numbers of no unit connected to distances, in a scene in metres
UNITS = b"""//Maya ASCII 2025 scene
requires maya "2025";
currentUnit -l meter -a degree -t film;
createNode transform -n "from";
\taddAttr -ci true -sn "free" -ln "free" -at "double3" -nc 3;
\taddAttr -ci true -sn "freeX" -ln "freeX" -at "double" -p "free";
\taddAttr -ci true -sn "freeY" -ln "freeY" -at "double" -p "free";
\taddAttr -ci true -sn "freeZ" -ln "freeZ" -at "double" -p "free";
\tsetAttr ".free" -type "double3" 1 2 3 ;
createNode transform -n "to";
connectAttr "from.free" "to.t";
"""


def test_numbers_come_as_centimetres(tmp_path: Path) -> None:
    """As Maya answers, for the compound and for each of its children."""
    path = tmp_path / "units.ma"
    path.write_bytes(UNITS)
    cmds = py_maya_scene.parse(path).cmds
    assert cmds.getAttr("to.translate") == [pytest.approx((0.01, 0.02, 0.03))]
    assert cmds.getAttr("to.translateY") == pytest.approx(0.02)
    assert cmds.xform("to", query=True, translation=True) == pytest.approx(
        [0.01, 0.02, 0.03]
    )


def test_angles_in_radians() -> None:
    """As Maya answers in a scene whose angles are in radians."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2022" / "transforms.ma").cmds
    cmds.createNode("transform", name="n")
    for time, value in ((1, 1), (10, 2), (20, -1)):
        cmds.setKeyframe("n.rx", time=time, value=value)
    cmds.keyTangent("n.rx", edit=True, index=(1, 1), inAngle=0.5)
    shown = cmds.keyTangent("n.rx", query=True, inAngle=True)
    assert shown == pytest.approx([0.0, 0.5, 0.0])
    shown = cmds.keyTangent("n.rx", query=True, ix=True)
    assert shown == pytest.approx([1.0, 0.076049, 1.0], abs=1e-6)
    camera, _ = cmds.camera()
    wide = cmds.camera(camera, query=True, horizontalFieldOfView=True)
    assert wide == pytest.approx(0.95002, abs=1e-5)
    (box,) = cmds.polyCube(constructionHistory=False)
    _, lattice, _ = cmds.lattice(box, rotation=(0.5, 0.2, 0.1))
    assert cmds.getAttr(f"{lattice}.rotate") == [pytest.approx((0.5, 0.2, 0.1))]


def test_a_scale_of_two_targets_is_their_mean() -> None:
    cmds = _keyed().cmds
    for name, size in (("one", 2), ("two", 4), ("held", 1)):
        cmds.createNode("transform", name=name)
        cmds.setAttr(f"{name}.scale", size, size, size)
    cmds.scaleConstraint("one", "two", "held")
    (shown,) = cmds.getAttr("held.scale")
    assert shown == pytest.approx((8**0.5,) * 3)


def test_moved_nodes_keep_their_paths_listed(tmp_path: Path) -> None:
    """A `.ma` whose nodes holding paths were moved saves, and its
    externalContentTable lists the paths of the moved nodes."""
    os.environ.setdefault("PY_MAYA_SAMPLES", (SAMPLES / "maya2022").as_posix())
    scene = py_maya_scene.parse(SAMPLES / "maya2022" / "deps.ma")
    scene.cmds.parent("mySphere", "transform1", "transform2", relative=True)
    scene.save_as(tmp_path / "moved.ma")
    again = py_maya_scene.parse(tmp_path / "moved.ma")
    assert again.cmds.ls("gpuCache1", long=True) == ["|transform2|transform1|gpuCache1"]
    assert again._storage.metadata() == scene._storage.metadata()


def test_parent_and_rename_take_lists_before_the_selection() -> None:
    """A list of several names stands for them all, the selection does not
    come in. Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "queries.ma").cmds
    group = cmds.createNode("transform", name="grp")
    assert cmds.ls(selection=True) == [group]
    assert cmds.parent(["mixed", group]) == ["mixed"]
    assert cmds.listRelatives("mixed", parent=True) == [group]
    cmds.select("source1")
    assert cmds.rename(["mixed", "renamed"]) == "renamed"
    assert cmds.objExists("source1")


def test_select_add_keeps_a_name_once() -> None:
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "queries.ma").cmds
    cmds.select("mixed", "mixed", add=True)
    assert cmds.ls(selection=True) == ["mixed"]


def test_refused_delete_leaves_conversions_alone() -> None:
    """A `delete` refused for one of its nodes changes nothing, the source
    of a conversion node it would delete is not connected around it."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "refedits.ma").cmds
    cmds.createNode("transform", name="spin")
    cmds.createNode("transform", name="grown")
    cmds.connectAttr("spin.rx", "grown.sx")
    (conversion,) = cmds.ls(type="unitConversion")
    cmds.createNode("transform", name="held", parent="spin")
    cmds.instance("spin", name="twin")
    with pytest.raises(NotImplementedError):
        # An instanced node
        cmds.delete(conversion, "spin|held")
    assert cmds.ls(type="unitConversion") == [conversion]
    assert cmds.listConnections("grown.sx", source=True) == [conversion]


def test_disconnect_through_a_shared_conversion_is_refused() -> None:
    """Maya leaves a conversion node that feeds other plugs in an odd state
    once a connection through it goes."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "queries.ma").cmds
    cmds.connectAttr("source1.rx", "mixed.sx")
    (conversion,) = cmds.listConnections("mixed.sx", source=True)
    cmds.connectAttr(f"{conversion}.output", "shown.driven", force=True)
    with pytest.raises(NotImplementedError):
        cmds.disconnectAttr("source1.rx", "mixed.sx")
    assert cmds.listConnections("mixed.sx", source=True) == [conversion]


def test_deep_hierarchies_give_their_world_matrix() -> None:
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    parent = None
    for number in range(800):
        flags = {"name": f"level{number}"}
        if parent is not None:
            flags["parent"] = parent
        parent = cmds.createNode("transform", **flags)
        cmds.setAttr(f"{parent}.translateX", 1)
    assert cmds.xform(parent, query=True, worldSpace=True, translation=True)[0] == 800


def test_parent_keeps_locked_values() -> None:
    """`parent` leaves a locked translation as it is and still turns the
    node to keep its place. Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    cmds.createNode("transform", name="turned")
    cmds.setAttr("turned.rotateY", 90)
    cmds.setAttr("turned.translateX", 3)
    cmds.createNode("transform", name="held")
    cmds.setAttr("held.translate", 1, 2, 3)
    cmds.setAttr("held.translate", lock=True)
    assert cmds.parent("held", "turned") == ["held"]
    assert cmds.getAttr("held.translate") == [(1.0, 2.0, 3.0)]
    rotation = cmds.getAttr("held.rotate")[0]
    assert all(math.isclose(a, b, abs_tol=1e-9) for a, b in zip(rotation, (0, -90, 0)))


@pytest.mark.parametrize(
    ("kind", "child", "expected"),
    [
        ("long3", "long", ["long3", "short3", "float3", "double3"]),
        (
            "reflectance",
            "float",
            ["reflectanceRGB", "float3", "double3", "short3", "long3"],
        ),
        ("spectrum", "float", ["spectrumRGB", "float3", "double3", "short3", "long3"]),
        ("double4", "double", ["double4"]),
    ],
)
def test_add_attr_data_types_follow_the_stored_order(
    kind: str, child: str, expected: list[str]
) -> None:
    """Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    node = cmds.createNode("transform")
    cmds.addAttr(node, longName="top", attributeType=kind)
    for axis in "XYZW"[: 4 if kind == "double4" else 3]:
        cmds.addAttr(node, longName=f"top{axis}", attributeType=child, parent="top")
    assert cmds.addAttr(f"{node}.top", query=True, dataType=True) == expected


def test_an_empty_list_stands_for_the_selection_after_numbers() -> None:
    """`move`, `rotate` and `scale` take the selection for an empty list,
    other commands take it for no argument only. Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    node = cmds.createNode("transform", name="picked")
    holder = cmds.sets(name="holder", empty=True)
    cmds.select(node)
    cmds.move(1, 2, 3, [])
    cmds.rotate(10, 0, 0, [])
    cmds.scale(2, 2, 2, [])
    assert cmds.getAttr(f"{node}.translate") == [(1.0, 2.0, 3.0)]
    assert cmds.getAttr(f"{node}.rotate") == [(10.0, 0.0, 0.0)]
    assert cmds.getAttr(f"{node}.scale") == [(2.0, 2.0, 2.0)]
    cmds.sets([], addElement=holder)
    assert cmds.sets(holder, query=True) is None
    cmds.delete([])
    assert cmds.objExists(node)
    cmds.delete()
    assert not cmds.objExists(node)


def test_moves_leave_locked_and_connected_numbers() -> None:
    """`xform`, `move`, `rotate` and `scale` set the numbers that are free and
    leave the others, with no error. Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    node = cmds.createNode("transform", name="held")
    driver = cmds.createNode("transform", name="driver")
    cmds.setAttr(f"{driver}.translate", 7, 8, 9)
    cmds.connectAttr(f"{driver}.translateY", f"{node}.translateY")
    cmds.setAttr(f"{node}.translateX", lock=True)
    cmds.setAttr(f"{node}.rotateX", lock=True)
    cmds.xform(node, translation=(1, 2, 3))
    assert cmds.getAttr(f"{node}.translate") == [(0.0, 8.0, 3.0)]
    cmds.rotate(10, 20, 30, node)
    assert cmds.getAttr(f"{node}.rotate")[0][:2] == (0.0, 20.0)
    cmds.select(clear=True)
    cmds.move(1, 2, 3)


def test_xform_object_space_translation_follows_the_axes() -> None:
    """Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    node = cmds.createNode("transform", name="turned")
    cmds.setAttr(f"{node}.rotateY", 90)
    cmds.xform(node, objectSpace=True, translation=(1, 2, 3))
    found = cmds.getAttr(f"{node}.translate")[0]
    assert all(math.isclose(a, b, abs_tol=1e-9) for a, b in zip(found, (3, 2, -1)))
    found = cmds.xform(node, query=True, objectSpace=True, translation=True)
    assert all(math.isclose(a, b, abs_tol=1e-9) for a, b in zip(found, (1, 2, 3)))
    assert cmds.xform(node, query=True, translation=True) == list(
        cmds.getAttr(f"{node}.translate")[0]
    )


def test_light_shading_node_selects_the_light() -> None:
    """Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    made = cmds.shadingNode("spotLight", asLight=True)
    (shape,) = cmds.listRelatives(made, shapes=True, fullPath=True)
    assert cmds.ls(selection=True, long=True) == [shape]
    assert cmds.listConnections(shape, plugs=True) == ["lightList1.lights[0]"]


def test_byte_attributes_keep_their_limits() -> None:
    """Maya writes `-min 0 -max 255`, the default put within the limits
    given. Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    node = cmds.createNode("transform", name="flags")
    cmds.addAttr(node, longName="flagA", attributeType="byte", minValue=1, maxValue=4)
    assert cmds.attributeQuery("flagA", node=node, minimum=True) == [0.0]
    assert cmds.attributeQuery("flagA", node=node, maximum=True) == [255.0]
    assert cmds.attributeQuery("flagA", node=node, listDefault=True) == [1.0]


def test_select_hierarchy_order() -> None:
    """A named node then what is under it, intermediate shapes left out. A
    name given again goes last, what came along stays. Measured in Maya 2022."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    top = cmds.createNode("transform", name="top1")
    mid = cmds.createNode("transform", name="mid", parent=top)
    cmds.createNode("mesh", name="midShape", parent=mid)
    original = cmds.createNode("mesh", name="midShapeOrig", parent=mid)
    cmds.setAttr(f"{original}.intermediateObject", 1)
    cmds.createNode("transform", name="leaf", parent=mid)
    cmds.select(top, hierarchy=True)
    whole = ["|top1", "|top1|mid", "|top1|mid|midShape", "|top1|mid|leaf"]
    assert cmds.ls(selection=True, long=True) == whole
    cmds.select(mid, top, hierarchy=True)
    assert cmds.ls(selection=True, long=True) == [*whole[1:], "|top1"]


def test_add_attr_edit_leaves_out_flags_it_does_not_edit() -> None:
    """Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    node = cmds.createNode("transform", name="edited")
    cmds.addAttr(
        node, longName="amount", attributeType="double", minValue=0, maxValue=10
    )
    plug = f"{node}.amount"
    with pytest.raises(RuntimeError, match="does not support editing"):
        cmds.addAttr(plug, edit=True, keyable=True)
    cmds.addAttr(plug, edit=True, defaultValue=3, keyable=True)
    assert cmds.addAttr(plug, query=True, defaultValue=True) == 3.0
    assert cmds.addAttr(plug, query=True, keyable=True) is False
    cmds.addAttr(plug, edit=True, hasMaxValue=False)
    assert cmds.addAttr(plug, query=True, maxValue=True) is None
    cmds.addAttr(plug, edit=True, category="foo")
    assert cmds.addAttr(plug, query=True, category=True) == ["foo"]


def test_sets_add_members_last_named_first() -> None:
    """`addElement` and `forceElement` add the last named first, a new set
    keeps the order given. Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    for name in ("cc", "aa", "bb"):
        cmds.createNode("transform", name=name)
    holder = cmds.sets(name="later", empty=True)
    cmds.sets("cc", "aa", "bb", addElement=holder)
    found = cmds.listConnections(
        f"{holder}.dagSetMembers", connections=True, plugs=True
    )
    assert found[1::2] == ["bb.instObjGroups", "aa.instObjGroups", "cc.instObjGroups"]
    made = cmds.sets("cc", "aa", "bb", name="made")
    found = cmds.listConnections(f"{made}.dagSetMembers", connections=True, plugs=True)
    assert found[1::2] == ["cc.instObjGroups", "aa.instObjGroups", "bb.instObjGroups"]


def test_shading_groups_take_surfaces_under_a_transform() -> None:
    """Grandchildren included, cameras and empty transforms left out.
    Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    group = cmds.createNode("transform", name="outer")
    inner = cmds.createNode("transform", name="inner", parent=group)
    cmds.createNode("mesh", name="innerShape", parent=inner)
    holder = cmds.createNode("transform", name="holder")
    cmds.createNode("mesh", name="holderShape", parent=holder)
    cmds.createNode("camera", name="camShape", parent=holder)
    empty = cmds.createNode("transform", name="empty")
    shading = cmds.sets(
        name="shading", empty=True, renderable=True, noSurfaceShader=True
    )
    for target in (group, empty, holder):
        cmds.sets(target, forceElement=shading)
    assert sorted(cmds.sets(shading, query=True)) == ["holderShape", "innerShape"]


def test_new_shading_group_takes_a_freed_light_link() -> None:
    """Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    first = cmds.sets(name="first", empty=True, renderable=True, noSurfaceShader=True)
    second = cmds.sets(name="second", empty=True, renderable=True, noSurfaceShader=True)
    taken = cmds.listConnections(second, connections=True, plugs=True)[1]
    cmds.delete(first)
    third = cmds.sets(name="third", empty=True, renderable=True, noSurfaceShader=True)
    found = cmds.listConnections(third, connections=True, plugs=True)
    index = int(taken.split("[")[1].split("]")[0]) - 1
    assert found[1] == f"lightLinker1.link[{index}].object"
    assert found[3].startswith("materialInfo")


def test_relative_rotate_follows_the_rotate_order() -> None:
    """Measured in Maya 2025 on a node of rotate order zxy."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "units.ma").cmds
    cmds.rotate(7.41, -15.2, -13.66, "values", relative=True)
    found = cmds.xform("values", query=True, worldSpace=True, rotation=True)
    wanted = (21.441865139277024, 2.713189674401091, 19.103353930331206)
    assert all(math.isclose(a, b, abs_tol=1e-9) for a, b in zip(found, wanted))


def _taken_by(cmds: Any, plug: str) -> list[str]:
    found = cmds.listConnections(plug, source=False, destination=True) or []
    return [str(name) for name in found]


@pytest.mark.parametrize("extension", FORMATS)
def test_second_connection_of_a_plug_comes_first(
    extension: str, tmp_path: Path
) -> None:
    """Measured in Maya 2022 and 2025, a file too is read in its order."""
    source = SAMPLES / "maya2025" / f"names.{extension}"
    scene = py_maya_scene.parse(source)
    cmds = scene.cmds
    for name in "sabcd":
        cmds.createNode("transform", name=f"{name}_")
    for name in "abcd":
        cmds.connectAttr("s_.translateX", f"{name}_.translateX")
    assert _taken_by(cmds, "s_.translateX") == ["b_", "a_", "c_", "d_"]
    saved = tmp_path / f"saved.{extension}"
    scene.save_as(saved)
    again = py_maya_scene.parse(saved).cmds
    assert _taken_by(again, "s_.translateX") == ["b_", "a_", "c_", "d_"]

    for name in "bcd":
        cmds.disconnectAttr("s_.translateX", f"{name}_.translateX")
    cmds.connectAttr("s_.translateX", "d_.translateX")
    assert _taken_by(cmds, "s_.translateX") == ["d_", "a_"]
    # Forced again, it comes last
    cmds.connectAttr("s_.translateX", "b_.translateX")
    cmds.connectAttr("s_.translateX", "d_.translateX", force=True)
    assert _taken_by(cmds, "s_.translateX") == ["a_", "b_", "d_"]


def test_what_drives_a_plug_counts_in_its_order() -> None:
    """Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    for name in ("s", "driver", "a", "b", "c"):
        cmds.createNode("transform", name=f"{name}_")
    cmds.connectAttr("driver_.translateX", "s_.translateX")
    for name in "abc":
        cmds.connectAttr("s_.translateX", f"{name}_.translateX")
    assert _taken_by(cmds, "s_.translateX") == ["a_", "b_", "c_"]


def test_plugs_with_a_state_come_first() -> None:
    """Those locked or hidden before anything was connected. Measured in Maya
    2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    cmds.createNode("transform", name="from_")
    cmds.createNode("transform", name="to_")
    cmds.setAttr("from_.rotateY", lock=True)
    cmds.setAttr("from_.scaleX", keyable=False)
    cmds.setAttr("from_.translateX", keyable=True)
    for channel in ("visibility", "translateX", "scaleX", "rotateY"):
        cmds.connectAttr(f"from_.{channel}", f"to_.{channel}")
    found = cmds.listConnections("from_", connections=True, plugs=True)
    listed = [str(plug).partition(".")[2] for plug in found[::2]]
    assert listed == ["rotateY", "scaleX", "visibility", "translateX"]


def test_names_namespace_gives() -> None:
    """Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    assert cmds.namespace(addNamespace="held", absoluteName=True) == ":held"
    assert cmds.namespace(validateName="held:a b") == "held:a_b"
    assert cmds.namespace(validateName="lost:a b") == "a_b"
    assert cmds.namespace(addNamespace="he ld") == "he_ld"
    assert cmds.namespace(addNamespace="he ld") == "he_ld1"
    with pytest.raises(RuntimeError, match="'he_ld' already exists"):
        cmds.namespace(addNamespace="he_ld")
    assert cmds.namespace(exists="", parent="held") is False
    cmds.namespace(addNamespace="held:under")
    with pytest.raises(RuntimeError, match="'held' is not empty"):
        cmds.namespace(removeNamespace="held")
    cmds.namespace(removeNamespace="held:under")
    assert cmds.namespace(rename=("held", "he ld")) == "held"
    assert cmds.namespace(exists="he_ld2")
    assert cmds.namespace(query=True, isRootNamespace=":") is True
    with pytest.raises(RuntimeError, match="Parent namespace '' does not exist"):
        cmds.namespace(addNamespace="other", parent="")


def test_tangents_never_go_back_in_time() -> None:
    """Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    for given, cut in ((135, 90), (180, 90), (-100, -90), (270, -90), (400, 40)):
        node = cmds.createNode("transform")
        for time, value in ((1, 0), (5, 3), (9, 4)):
            cmds.setKeyframe(f"{node}.tx", time=time, value=value)
        cmds.keyTangent(f"{node}.tx", edit=True, index=(1, 1), outAngle=given)
        angles = cmds.keyTangent(f"{node}.tx", query=True, outAngle=True)
        assert angles[1] == pytest.approx(cut)


def test_history_through_a_compound() -> None:
    """What drives a compound is no history of what its child drives.
    Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    for name in "abc":
        cmds.createNode("transform", name=f"{name}_")
    cmds.connectAttr("a_.rotate", "b_.rotate")
    cmds.connectAttr("b_.rotateZ", "c_.rotateZ")
    assert cmds.listHistory("c_") == ["c_", "b_"]
    assert cmds.listHistory("a_", future=True) == ["a_", "b_"]
    cmds.disconnectAttr("a_.rotate", "b_.rotate")
    cmds.disconnectAttr("b_.rotateZ", "c_.rotateZ")
    cmds.connectAttr("a_.rotateZ", "b_.rotateZ")
    cmds.connectAttr("b_.rotate", "c_.rotate")
    assert cmds.listHistory("c_") == ["c_", "b_", "a_"]


def test_skin_with_no_geometry_stays_with_a_joint() -> None:
    """Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    cmds.select(clear=True)
    joints = [cmds.createNode("joint", name=f"bone{i}_") for i in (1, 2)]
    box = cmds.polyCube(constructionHistory=False, name="box_")[0]
    (skin,) = cmds.skinCluster(*joints, box, toSelectedBones=True)
    cmds.deformer(skin, edit=True, geometry=box, remove=True)
    cmds.delete(joints[1])
    assert cmds.objExists(skin)
    cmds.delete(joints[0])
    assert not cmds.objExists(skin)


def test_deleting_a_skin_unlocks_meshes_only() -> None:
    """A curve keeps the locks the bind gave its transform. Measured in Maya
    2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    cmds.select(clear=True)
    joint = cmds.joint(name="bone")
    box = cmds.polyCube(constructionHistory=False, name="box_")[0]
    line = cmds.curve(degree=1, point=[(0, 0, 0), (1, 0, 0)], name="line_")
    for shape in (box, line):
        cmds.skinCluster(joint, shape, toSelectedBones=True)
        cmds.delete(shape, constructionHistory=True)
    assert cmds.getAttr(f"{box}.translateX", lock=True) is False
    assert cmds.getAttr(f"{line}.translateX", lock=True) is True


def test_shape_in_a_namespace_keeps_its_name() -> None:
    """Its transform gets the next number, the shape keeps the name given.
    With no namespace the shape follows the transform. Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    assert cmds.createNode("mesh", name="ns:targetShape") == "ns:target1|ns:targetShape"
    cmds.createNode("transform", name="plain")
    assert cmds.createNode("mesh", name="plainShape") == "plain1Shape"


def test_refused_edits_write_nothing() -> None:
    """An edit a command refuses leaves the file as it was, whatever the
    command would have made first."""
    refusals: tuple[tuple[str, str, tuple[str, ...], dict[str, Any]], ...] = (
        ("rig", "duplicate", ("body",), {"upstreamNodes": True}),
        ("points", "createDisplayLayer", ("nope",), {"name": "broken"}),
        ("rig", "aimConstraint", ("leader", "limited"), {"worldUpType": "object"}),
        ("rig", "blendShape", ("bump", "blob"), {"parallel": True}),
        (
            "rig",
            "skinCluster",
            ("bodySkin",),
            {
                "edit": True,
                "removeInfluence": "ankle",
                "addInfluence": "leader",
                "weight": 1,
            },
        ),
    )
    for scene_name, command, args, flags in refusals:
        scene = py_maya_scene.parse(SAMPLES / "maya2025" / f"{scene_name}.ma")
        before = scene._storage.to_bytes()
        with pytest.raises((NotImplementedError, ValueError)):
            getattr(scene.cmds, command)(*args, **flags)
        assert scene._storage.to_bytes() == before, command


def test_session_commands_answer_as_a_batch_session(tmp_path: Path) -> None:
    """Undo, refresh and preferences change nothing in the file, plugins are
    those the file requires, and `error` raises as Maya does."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "deps.ma").cmds
    cmds.undoInfo(openChunk=True)
    cmds.undoInfo(closeChunk=True)
    assert cmds.undoInfo(query=True, state=True) is True
    cmds.refresh()
    assert cmds.optionVar(query="unknownPreference") == 0
    cmds.optionVar(intValue=("count", 3))
    assert cmds.optionVar(query="count") == 3
    assert cmds.optionVar(exists="count")
    cmds.optionVar(remove="count")
    assert not cmds.optionVar(exists="count")
    assert cmds.about(batch=True) is True
    assert cmds.about(version=True) == "2025"
    assert cmds.pluginInfo("gpuCache", query=True, loaded=True) is True
    assert cmds.pluginInfo("noSuchPlugin", query=True, loaded=True) is False
    called = []
    cmds.evalDeferred(lambda: called.append(True))
    assert called == [True]
    with pytest.raises(RuntimeError, match="stop here"):
        cmds.error("stop here")
    folder = cmds.internalVar(userTmpDir=True)
    assert folder.endswith("/") and "\\" not in folder
    assert Path(folder) == Path(tempfile.gettempdir())


def test_baked_shapes_store_no_tweaks(tmp_path: Path) -> None:
    """Maya finds no point in a curve that has tweaks next to its points and
    no history."""
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "points.ma")
    cmds = scene.cmds
    cmds.cluster("wavy")
    cmds.move(1, 1, 1, "wavy.cv[1]", relative=True)
    cmds.cluster("cageLattice")
    cmds.move(1, 2, 3, "cageLattice.pt[1][1][0]", relative=True)
    cmds.delete("wavy", "cageLattice", constructionHistory=True)
    scene.save_as(tmp_path / "baked.ma")
    again = py_maya_scene.parse(tmp_path / "baked.ma")
    for name in ("wavy|curveShape1", "cageLatticeShape"):
        stored = [attribute.name for attribute in again.node(name).attributes]
        assert "cp" not in stored
        assert "tw" not in stored
    points = again.cmds.xform(
        "wavy.cv[1]", query=True, objectSpace=True, translation=True
    )
    assert points == pytest.approx([11, 9, 1], abs=1e-6)


def test_baked_mesh_keeps_its_tweaks_in_a_mb(tmp_path: Path) -> None:
    """A mesh record after the tweaks has the name Maya reads them with."""
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "points.mb")
    cmds = scene.cmds
    cmds.polyCube(name="box")
    cmds.move(0, 1, 0, "box.vtx[0]", relative=True)
    cmds.makeIdentity("box", apply=True)
    cmds.move(0, 0, 1, "box.vtx[1]", relative=True)
    cmds.delete("box", constructionHistory=True)
    scene.save_as(tmp_path / "baked.mb")
    data = (tmp_path / "baked.mb").read_bytes()
    records = data[data.index(b"boxShape\x00") :]
    assert records.index(b"pt[0:1]\x00") < records.index(b"MESH")
    mesh = records[records.index(b"MESH") :][:40]
    assert b"ci\x00" in mesh


@pytest.mark.parametrize("deformed", [False, True])
@pytest.mark.parametrize("extension", ["ma", "mb"])
def test_connected_tweaks_are_kept_in_a_mb(
    extension: str, deformed: bool, tmp_path: Path
) -> None:
    """A mesh whose tweaks are connected has the name Maya adds them with."""
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / f"points.{extension}")
    scene.cmds.polyPlane(name="towel", constructionHistory=False)
    scene.cmds.spaceLocator(name="hook")
    scene.cmds.connectAttr("hook.ty", "towelShape.pnts[1].pnty")
    if deformed:
        scene.cmds.cluster("towel")
    scene.save_as(tmp_path / "driven.mb")
    data = (tmp_path / "driven.mb").read_bytes()
    name = b"towelShapeOrig\x00" if deformed else b"towelShape\x00"
    records = data[data.index(name) :]
    assert b"ci\x00" in records[records.index(b"MESH") :][:40]


def test_periodic_surface_points_repeat() -> None:
    """A surface closed along v stores its first three rows again at the
    end, which follow the points they repeat."""
    points = [0.0] * (4 * 11 * 3)
    tube = geo.NurbsSurface(3, 3, 1, 8, 0, 2, False, 3, [], [], points, b"N")
    assert nurbs.repeats(tube, 1 * 11 + 2) == [13, 21]
    assert nurbs.repeats(tube, 1 * 11 + 5) == [16]
    ring = tube._replace(form_u=2, spans_u=4, degree_u=3, form_v=0)
    assert nurbs.repeats(ring, 2 * 11 + 5) == [27, 6 * 11 + 5]


def test_mesh_edits_keep_the_uvs_no_face_uses() -> None:
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "modelling.ma")
    mesh = topology(scene.cmds._connections(), scene.node("boxShape"))
    name, uvs, ids = mesh.uv_sets[0]
    spare = [0.9, 0.8, *uvs]
    mesh = mesh._replace(uv_sets=[(name, spare, [number + 1 for number in ids])])
    kept = [
        polygons.soften(mesh, range(4), 30.0),
        polygons.turn_over(mesh, None),
        polygons.triangulate(mesh, None),
    ]
    for edited in kept:
        assert edited.mesh.uv_sets[0][1] == spare
    dropped = [
        polygons.keep_faces(mesh, range(len(polygons.Draft(mesh).faces))),
        polygons.merge_vertices(mesh, None, 0.0, False),
    ]
    for edited in dropped:
        assert edited.mesh.uv_sets[0][1:] == (uvs, ids)


def test_deleted_attribute_leaves_the_file_table(tmp_path: Path) -> None:
    """The externalContentTable lists the path of an added attribute, which
    goes with it."""
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "deps.ma", load_references=False)
    cmds = scene.cmds
    holder = cmds.ls(type="file")[0]
    cmds.addAttr(holder, longName="pic", dataType="string", usedAsFilename=True)
    cmds.setAttr(f"{holder}.pic", "C:/pic.png", type="string")
    scene.save_as(tmp_path / "with.ma")
    text = (tmp_path / "with.ma").read_text(encoding="cp1252")
    row = rf"\"{holder}\" \"fileTextureName\""
    assert text.count(row) == 1
    text = text.replace(row, rf"\"{holder}\" \"pic\"")
    (tmp_path / "with.ma").write_text(text, encoding="cp1252")
    scene = py_maya_scene.parse(tmp_path / "with.ma", load_references=False)
    scene.cmds.deleteAttr(f"{holder}.pic")
    scene.save_as(tmp_path / "without.ma")
    assert "pic" not in (tmp_path / "without.ma").read_text(encoding="cp1252")


def test_matrix_answers_are_copies() -> None:
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "points.ma").cmds
    cmds.createNode("multMatrix", name="chain")
    before = cmds.getAttr("chain.matrixSum")
    before[12] = 99.0
    assert cmds.getAttr("chain.matrixSum")[12] == 0


def test_first_target_adds_the_attribute_of_the_aliases(tmp_path: Path) -> None:
    """A blend shape made with no target gets the attribute that holds its
    aliases with its first one, without which Maya stops reading a `.ma`."""
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "points.ma")
    for name in ("base", "aim"):
        scene.cmds.polyPlane(name=name, constructionHistory=False)
    scene.cmds.blendShape("base", name="blend")
    scene.cmds.blendShape("blend", edit=True, target=["base", 0, "aim", 1])
    path = tmp_path / "targets.ma"
    scene.save_as(path)
    record = path.read_text(encoding="utf-8").split('-n "blend"')[1]
    record = record.split("createNode")[0]
    assert record.index('addAttr -ci true -h true -sn "aal"') < record.index('".aal"')
