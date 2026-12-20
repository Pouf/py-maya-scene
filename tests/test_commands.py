from __future__ import annotations

import json
import os
import re
import tempfile
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest

import py_maya_scene
from py_maya_scene.commands import references
from py_maya_scene.data.command_flags import COMMAND_FLAGS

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
# Maya lists the connections of a plug, and so the members of a set, in an
# order files do not give
UNORDERED = ("listConnections", "connectionInfo", "sets")
# An attribute the gpuCache plugin adds to its node and shows in the channel
# box, which the `addAttr` of the file does not tell
PLUGIN_STATE = re.compile(r'"cacheStartFrame".*"channelBox"')


def _id(path: Path) -> str:
    return path.relative_to(SAMPLES).as_posix()


def _calls(path: Path, extension: str) -> list[dict[str, Any]]:
    """The calls Maya answered for the scene's file of that format."""
    calls = []
    for call in json.loads(path.read_text(encoding="ascii")):
        calls.append(call["formats"][extension] if "formats" in call else call)
    return calls


def _scene_file(path: Path, extension: str) -> Path:
    return path.with_name(path.name.replace(".commands.json", f".{extension}"))


def test_every_scene_has_answers() -> None:
    scenes = []
    for version in ("maya2022", "maya2025"):
        scenes += sorted(p.with_suffix("") for p in (SAMPLES / version).glob("*.mb"))
    assert len(scenes) == 46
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


def _answer(scene: py_maya_scene.Scene, call: dict[str, Any]) -> tuple[str, Any]:
    """What `scene.cmds` answers the call: its result, the class of what it
    raises, or `todo` for a command or a flag not handled yet."""
    method = getattr(scene.cmds, call["command"], None)
    if method is None:
        return "todo", None
    try:
        return "result", method(*call["args"], **call["flags"])
    except NotImplementedError:
        return "todo", None
    except (RuntimeError, ValueError, TypeError) as error:
        return "error", type(error).__name__


def _groups(values: list[Any], size: int) -> list[str]:
    """The values `size` by `size`, sorted, to compare whatever the order."""
    groups = [values[index : index + size] for index in range(0, len(values), size)]
    return sorted(json.dumps(group) for group in groups)


def _of_set(scene: py_maya_scene.Scene, call: dict[str, Any]) -> bool:
    """Whether the call lists the relatives of a set, which Maya takes for
    its members, in an order files do not give."""
    args = call["args"]
    if call["command"] != "listRelatives" or len(args) != 1:
        return False
    try:
        return bool(scene.cmds.ls(args[0], type="objectSet"))
    except (NotImplementedError, TypeError, RuntimeError):
        return False


def _agrees(
    call: dict[str, Any], kind: str, got: Any, folder: str, unordered: bool = False
) -> bool:
    if "error" in call:
        return kind == "error" and got == call["error"][0]
    if kind != "result":
        return False
    want = json.loads(SESSION_PLUG.sub("*", json.dumps(call["result"])))
    # A path the file stores with the variable Maya saved it with
    got = json.dumps(got).replace("$PY_MAYA_SAMPLES", folder)
    got = json.loads(SESSION_PLUG.sub("*", got))
    if (
        (unordered or call["command"] in UNORDERED)
        and isinstance(want, list)
        and isinstance(got, list)
    ):
        size = 2 if call["flags"].get("connections") else 1
        return _groups(got, size) == _groups(want, size)
    # As text, so that a whole number does not pass for a decimal one
    return json.dumps(got) == json.dumps(want)


@lru_cache(maxsize=None)
def _replay(path: Path, extension: str) -> tuple[Counter[str], list[str]]:
    """Replay Maya's calls on the scene: how many agree, are left out or are
    not handled yet, and the calls answered otherwise."""
    scene = py_maya_scene.parse(_scene_file(path, extension))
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


def _replay_calls(
    scene: py_maya_scene.Scene,
    folder: str,
    calls: list[dict[str, Any]],
    counts: Counter[str],
    different: list[str],
) -> None:
    listed: set[str] = set()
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
        if PLUGIN_STATE.search(text):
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
        elif _agrees(call, kind, got, folder, _of_set(scene, call)):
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
    assert counts["same"] > 81000
    assert counts["left out"] < 2500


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
createNode animCurveTL -n "box_translateX";
\tsetAttr -s 2 ".ktv[0:1]"  1 0 24 10;
createNode animCurveTL -n "box_translateY";
\tsetAttr ".pst" 1;
\tsetAttr -s 2 ".ktv[0:1]"  1 0 4 10;
createNode animCurveTL -n "box_translateZ";
\tsetAttr -s 2 ".ktv[0:1]"  1 3 4 10;
select -ne :time1;
\tsetAttr ".o" 12;
connectAttr "box_translateX.o" "box.tx";
connectAttr "box_translateY.o" "box.ty";
connectAttr "box_translateZ.o" "box.tz";
"""


def test_animation_curves_are_refused_where_maya_interpolates(tmp_path: Path) -> None:
    """A curve gives a value where no key is interpolated, not between two
    keys nor past the last one when it goes on from there."""
    path = tmp_path / "curves.ma"
    path.write_bytes(CURVES)
    cmds = py_maya_scene.parse(path).cmds
    with pytest.raises(NotImplementedError, match="not at a key"):
        cmds.getAttr("box.translateX")
    with pytest.raises(NotImplementedError, match="not at a key"):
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
# a node under a moved parent by changing its values, and makes instances
REFUSED = {
    "instances": [],
    "names": [
        "connect a name of two",
        "connect an angle to a number in degrees",
        "connect a length to an angle in centimetres",
        "disconnect a constraint",
        "create an unknown type",
        "create under a shape",
        "delete a node and a locked one",
        "delete a constraint",
        "delete a constraint target",
        "delete a history node",
        "delete history",
        "parent a dg node",
        "parent under a dg node",
        "parent keeping the place under a moved group",
        "parent an instance",
    ],
    "queries": [
        "keyed",
        "connect in a loop",
        "connect an angle to a length",
        "connect a length to a number",
        "connect an angle to a number",
        "connect a compound to a number",
        "connect lengths to numbers",
        "connect a message to a number",
        "connect to an output",
        "connect the time",
        "connect a matrix",
        "connect an output",
        "disconnect through a conversion",
        "add to a default node",
        "edit an added attribute",
        "delete a conversion",
    ],
    "units": [
        "animated",
        "animated time",
        "lock animated",
        "double array",
        "double array counted",
        "int array",
        "matrix data",
        "matrix data loose",
        "matrix attribute",
        "vector array",
        "point array",
        "default node",
        "default node number",
        "lock a default node",
        "lock name",
    ],
}


ELEMENT = re.compile(r"\[[0-9]+\]")


def _read_again(call: dict[str, Any], got: Any) -> tuple[dict[str, Any], Any]:
    """A call and its answer as they compare once a file was read again
    after nodes were deleted or parented. A file lists its nodes in the order
    it creates them, which `parent` changes, and a connection made with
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


def _differing(
    scene: py_maya_scene.Scene,
    calls: list[dict[str, Any]],
    folder: str,
    stage: str,
    again: bool = False,
) -> list[str] | None:
    """The calls `scene.cmds` answers otherwise than Maya, None when it does
    not handle one of them yet. `again` is for a file read again after nodes
    were deleted or parented."""
    different = []
    for call in calls:
        kind, got = _answer(scene, call)
        if kind == "todo":
            return None
        if again and kind == "result":
            call, got = _read_again(call, got)
        if not _agrees(call, kind, got, folder, _of_set(scene, call)):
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
                found[current] = []
        elif words[:1] == ["addAttr"] and current is not None:
            found[current].append(" ".join(words))
    return found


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
            for number, case in enumerate(json.loads(path.read_text(encoding="ascii"))):
                case = case["formats"][extension] if "formats" in case else case
                scene = py_maya_scene.parse(source)
                calls = case["edits"] + case["queries"]
                found = _differing(scene, calls, folder, case["name"])
                moved = False
                for call in case["edits"]:
                    moved = moved or call["command"] in ("delete", "parent")
                for target in targets:
                    if found is None:
                        break
                    saved = Path(temp) / f"{number}.{target}"
                    scene.save_as(saved)
                    again = py_maya_scene.parse(saved)
                    stage = f"{case['name']}, saved as {target}"
                    queries = case["queries"]
                    found += _differing(again, queries, folder, stage, moved) or []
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
    assert refused == REFUSED[path.name.replace(".edits.json", "")]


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


def test_byte_attributes_keep_their_limits() -> None:
    """Maya writes `-min 0 -max 255`, the default put within the limits
    given. Measured in Maya 2022 and 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    node = cmds.createNode("transform", name="flags")
    cmds.addAttr(node, longName="flagA", attributeType="byte", minValue=1, maxValue=4)
    assert cmds.attributeQuery("flagA", node=node, minimum=True) == [0.0]
    assert cmds.attributeQuery("flagA", node=node, maximum=True) == [255.0]
    assert cmds.attributeQuery("flagA", node=node, listDefault=True) == [1.0]


def test_shape_in_a_namespace_keeps_its_name() -> None:
    """Its transform gets the next number, the shape keeps the name given.
    With no namespace the shape follows the transform. Measured in Maya 2025."""
    cmds = py_maya_scene.parse(SAMPLES / "maya2025" / "names.ma").cmds
    assert cmds.createNode("mesh", name="ns:targetShape") == "ns:target1|ns:targetShape"
    cmds.createNode("transform", name="plain")
    assert cmds.createNode("mesh", name="plainShape") == "plain1Shape"
