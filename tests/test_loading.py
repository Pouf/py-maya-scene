"""The references a scene loads when it is parsed."""

from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path

import pytest

import py_maya_scene

SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "models"
FORMATS = ["mb", "ma"]
# What Maya loads when it opens each scene, by `scripts/mayapy/dump_loaded.py`
LOADED = sorted(SAMPLES.glob("*/*.loaded.json"))
VERSIONS = ["maya2022", "maya2025"]

# Default nodes of the Arnold plugin, which Maya adds to a scene that requires it
PLUGIN_NODES = re.compile(r"defaultArnold(RenderOptions|Filter|Driver|DisplayDriver)")

# What every scene Maya makes has, a node and a connection
FIRST = """createNode transform -n "first";
createNode transform -n "second";
connectAttr "first.v" "second.v";"""
HEADER = '//Maya ASCII 2025 scene\nrequires maya "2025";\n'


def _id(path: Path) -> str:
    return path.relative_to(SAMPLES).as_posix()


def _write(folder: Path, name: str, *lines: str) -> Path:
    path = folder / f"{name}.ma"
    path.write_text(HEADER + "\n".join(lines) + "\n", encoding="ascii")
    return path


def _made(namespace: str, path: str) -> str:
    node = f"{namespace}RN"
    return f'file -r -ns "{namespace}" -dr 1 -rfn "{node}" -typ "mayaAscii" "{path}";'


def _listed(depth: int, namespace: str, path: str, deferred: bool = False) -> str:
    """A `file -rdi` line, by which Maya knows what to load."""
    wait = " -dr 1" if deferred else ""
    return (
        f'file -rdi {depth} -ns "{namespace}"{wait} -rfn "{namespace}RN" '
        f'-typ "mayaAscii" "{path}";'
    )


def _reference(namespace: str) -> str:
    node = f"{namespace}RN"
    edits = f'setAttr ".ed" -type "dataReferenceEdits" "{node}" "{node}" 0;'
    return f'createNode reference -n "{node}";\n\t{edits}'


def _loaded(scene: py_maya_scene.Scene) -> dict[str, bool]:
    cmds = scene.cmds
    found = {}
    for node in cmds.ls(type="reference"):
        if node != "sharedReferenceNode":
            found[node] = cmds.referenceQuery(node, isLoaded=True)
    return found


@pytest.mark.parametrize("path", LOADED, ids=_id)
@pytest.mark.parametrize("extension", FORMATS)
def test_parse_loads_what_maya_loads(
    path: Path, extension: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PY_MAYA_SAMPLES", path.parent.as_posix())
    truth = json.loads(path.read_text(encoding="ascii"))[extension]
    source = path.with_name(path.name.replace("loaded.json", extension))
    scene = py_maya_scene.parse(source)
    assert _loaded(scene) == truth["references"]
    listed = [n for n in truth["ls"] if not PLUGIN_NODES.fullmatch(n)]
    ours = [n for n in scene.cmds.ls() if not PLUGIN_NODES.fullmatch(n)]
    assert ours == listed
    assert scene.cmds.ls(long=True, dagObjects=True) == truth["dag"]
    assert any(node.is_referenced for node in scene.nodes)


@pytest.mark.parametrize("extension", FORMATS)
@pytest.mark.parametrize("name", ["refedits", "refs", "refs_nested", "stage"])
@pytest.mark.parametrize("version", VERSIONS)
def test_a_save_keeps_the_references(
    version: str,
    name: str,
    extension: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no edit every byte is kept, with one on a local node the file is
    the one a scene without its references loaded saves."""
    monkeypatch.setenv("PY_MAYA_SAMPLES", (SAMPLES / version).as_posix())
    path = SAMPLES / version / f"{name}.{extension}"
    scene = py_maya_scene.parse(path)
    scene.save_as(tmp_path / path.name)
    assert (tmp_path / path.name).read_bytes() == path.read_bytes()

    alone = py_maya_scene.parse(path, load_references=False)
    assert not any(node.is_referenced for node in alone.nodes)
    for number, edited in enumerate((scene, alone)):
        edited.node("persp").attr("translateX").value = 12.5
        edited.save_as(tmp_path / f"{number}.{extension}")
    saved = (tmp_path / f"0.{extension}").read_bytes()
    assert saved == (tmp_path / f"1.{extension}").read_bytes()
    assert saved != path.read_bytes()


def test_the_scene_tells_which_nested_references_load(tmp_path: Path) -> None:
    """Measured in Maya 2022 and 2025. The lines of the opened scene count,
    those of the referenced file do not."""
    _write(tmp_path, "leaf", 'createNode transform -n "leaf";')
    _write(
        tmp_path,
        "middle",
        _listed(1, "on", "leaf.ma"),
        _listed(1, "off", "leaf.ma", deferred=True),
        _listed(1, "gone", "leaf.ma"),
        _made("on", "leaf.ma"),
        _made("off", "leaf.ma"),
        _made("gone", "leaf.ma"),
        _reference("on"),
        _reference("off"),
        _reference("gone"),
    )
    top = _write(
        tmp_path,
        "top",
        _listed(1, "m", "middle.ma"),
        _listed(2, "m:on", "leaf.ma", deferred=True),
        _listed(2, "m:off", "leaf.ma"),
        _made("m", "middle.ma"),
        _reference("m"),
        'createNode transform -n "first";',
        'createNode transform -n "second";',
        'connectAttr "first.t" "second.t";',
    )
    scene = py_maya_scene.parse(top)
    assert _loaded(scene) == {
        "mRN": True,
        "m:onRN": False,
        "m:offRN": True,
        "m:goneRN": False,
    }
    # Loaded again, those the referenced file does not defer
    scene.cmds.file(unloadReference="mRN")
    scene.cmds.file(loadReference="mRN")
    assert _loaded(scene) == {
        "mRN": True,
        "m:onRN": True,
        "m:offRN": False,
        "m:goneRN": True,
    }


def test_a_reference_that_cannot_load_only_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The rest of the scene opens, and a save keeps every byte."""
    _write(tmp_path, "leaf", 'createNode transform -n "leaf";')
    (tmp_path / "junk.ma").write_bytes(b"not a scene")
    (tmp_path / "cache.abc").write_bytes(b"")
    alembic = _made("abc", "cache.abc").replace("mayaAscii", "Alembic")
    top = _write(
        tmp_path,
        "top",
        _made("good", "leaf.ma"),
        _made("moved", "elsewhere/leaf.ma"),
        _made("gone", "missing.ma"),
        _made("junk", "junk.ma"),
        _made("self", "top.ma"),
        alembic,
        *[_reference(n) for n in ("good", "moved", "gone", "junk", "self", "abc")],
    )
    text = top.read_text(encoding="ascii")
    lines = [
        _listed(1, n, p)
        for n, p in (
            ("good", "leaf.ma"),
            ("moved", "elsewhere/leaf.ma"),
            ("gone", "missing.ma"),
            ("junk", "junk.ma"),
            ("self", "top.ma"),
        )
    ]
    lines.append(_listed(1, "abc", "cache.abc").replace("mayaAscii", "Alembic"))
    top.write_text(
        text.replace(HEADER, HEADER + "\n".join(lines) + "\n"), encoding="ascii"
    )
    with caplog.at_level(logging.WARNING, logger="py_maya_scene"):
        scene = py_maya_scene.parse(top)
    warned = [record.getMessage().split(" ")[0] for record in caplog.records]
    assert sorted(warned) == ["abcRN", "goneRN", "junkRN", "selfRN"]
    # A file of the same name beside the scene stands for a missing one
    assert scene.cmds.ls("*:leaf") == ["good:leaf", "moved:leaf"]
    scene.save_as(tmp_path / "saved.ma")
    assert (tmp_path / "saved.ma").read_bytes() == top.read_bytes()


@pytest.mark.parametrize("extension", FORMATS)
def test_paths_change_with_references_loaded(
    extension: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`remap_paths` loads the references again from their new paths, and
    keeps the nodes, the references and what was done to them."""
    source = SAMPLES / "maya2025"
    monkeypatch.setenv("PY_MAYA_SAMPLES", source.as_posix())
    scene = py_maya_scene.parse(source / f"stage.{extension}")
    held = [node for node in scene.nodes if node.is_referenced and node.is_transform]
    node, reference = held[0], scene.references[0]
    node.attr("translateX").value = 7.0
    moved = tmp_path / "moved"
    moved.mkdir()
    for path in source.glob("prop.m[ab]"):
        shutil.copy(path, moved / path.name)

    def remap(path: str) -> str | None:
        name = path.rsplit("/", 1)[-1]
        return f"{moved.as_posix()}/{name}" if name.startswith("prop.") else None

    assert scene.remap_paths(remap) > 0
    assert reference.path.startswith(moved.as_posix())
    assert scene.references[0] is reference
    assert scene.node(node.path) is node
    assert node.attr("translateX").value == 7.0
    file = scene.cmds.referenceQuery(reference.node, filename=True)
    assert file.startswith(moved.as_posix())

    scene.save_as(tmp_path / f"out.{extension}")
    again = py_maya_scene.parse(tmp_path / f"out.{extension}")
    assert again.node(node.path).attr("translateX").value == 7.0


def test_paths_change_with_one_reference_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A scene parsed without its references keeps the others not loaded."""
    folder = SAMPLES / "maya2025"
    monkeypatch.setenv("PY_MAYA_SAMPLES", folder.as_posix())
    scene = py_maya_scene.parse(folder / "stage.ma", load_references=False)
    assert not any(_loaded(scene).values())
    scene.cmds.file(loadReference="bRN")
    before = _loaded(scene)
    assert before["bRN"] and not before["aRN"]
    scene.remap_paths(lambda path: path.replace("$PY_MAYA_SAMPLES", folder.as_posix()))
    assert _loaded(scene) == before


def test_the_edits_of_loaded_references_are_read_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PY_MAYA_SAMPLES", (SAMPLES / "maya2025").as_posix())
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "stage.mb")
    attribute, edits = scene.reference_edits()[0]
    with pytest.raises(NotImplementedError):
        attribute.value = edits


@pytest.mark.parametrize("change", ["remap_paths", "replace_strings"])
def test_paths_change_with_no_reference_loaded(change: str, tmp_path: Path) -> None:
    """The reference loads from its new path."""
    _write(tmp_path, "leaf", 'createNode transform -n "leaf";')
    lines = (_listed(1, "a", "gone.ma"), _made("a", "gone.ma"), _reference("a"))
    scene = py_maya_scene.parse(_write(tmp_path, "top", *lines))
    assert _loaded(scene) == {"aRN": False}
    assert getattr(scene, change)(lambda text: text.replace("gone.ma", "leaf.ma")) > 0
    assert _loaded(scene) == {"aRN": True}
    assert scene.cmds.ls("a:*") == ["a:leaf"]


# A node of the scene given one more parent, a transform it has under a node
# of the reference, as Maya 2025 writes it
INSTANCED = """createNode transform -n "loc";
createNode mesh -n "locShape" -p "loc";
createNode fosterParent -n "aRNfosterParent1";
createNode transform -n "copy" -p "aRNfosterParent1";
parent -s -nc -r -add "|loc|locShape" "copy" ;
createNode reference -n "aRN";
\tsetAttr ".ed" -type "dataReferenceEdits"
\t\t"aRN"
\t\t"aRN" 0
\t\t"aRN" 1
\t\t0 "|aRNfosterParent1|copy" "|a:grp" "-s -r ";
connectAttr "aRNfosterParent1.msg" "aRN.fp";"""


@pytest.mark.parametrize("extension", FORMATS)
def test_instances_under_referenced_nodes(extension: str, tmp_path: Path) -> None:
    """They stay instances once the reference is loaded, edited and saved."""
    child = 'createNode transform -n "grp";'
    _write(tmp_path, "child", child, 'createNode transform -n "sub" -p "grp";')
    lines = (_listed(1, "a", "child.ma"), _made("a", "child.ma"), INSTANCED, FIRST)
    top = _write(tmp_path, "top", *lines)
    if extension == "mb":
        py_maya_scene.parse(top, load_references=False).save_as(tmp_path / "top.mb")
        top = tmp_path / "top.mb"
    paths = ["|loc|locShape", "|a:grp|copy|locShape"]
    scene = py_maya_scene.parse(top)
    cmds = scene.cmds
    assert cmds.ls("locShape", allPaths=True, long=True) == paths
    children = cmds.listRelatives("a:grp", children=True, fullPath=True)
    assert children == ["|a:grp|a:sub", "|a:grp|copy"]
    cmds.setAttr("a:grp.translateX", 3)
    saved = tmp_path / f"saved.{extension}"
    scene.save_as(saved)
    again = py_maya_scene.parse(saved).cmds
    assert again.ls("locShape", allPaths=True, long=True) == paths
    assert again.getAttr("a:grp.translateX") == 3
    cmds.file(unloadReference="aRN")
    cmds.file(loadReference="aRN")
    assert cmds.ls("locShape", allPaths=True, long=True) == paths


@pytest.mark.parametrize("extension", FORMATS)
def test_no_reference_node_stays_after_the_last_reference(
    extension: str, tmp_path: Path
) -> None:
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / f"stage.{extension}")
    for node in ("aRN", "bRN"):
        scene.cmds.file(removeReference=True, referenceNode=node)
    scene.save_as(tmp_path / f"saved.{extension}")
    saved = py_maya_scene.parse(tmp_path / f"saved.{extension}")
    assert [node.name for node in saved.nodes if node.type == "reference"] == []


def test_a_reference_with_no_node_stays_unloaded(tmp_path: Path) -> None:
    _write(tmp_path, "leaf", 'createNode transform -n "leaf";')
    lines = (_listed(1, "a", "leaf.ma"), _made("a", "leaf.ma"))
    top = _write(tmp_path, "top", *lines, 'createNode transform -n "loc";')
    scene = py_maya_scene.parse(top)
    assert [reference.path for reference in scene.references] == ["leaf.ma"]
    assert [node.name for node in scene.nodes if node.is_referenced] == []
    scene.cmds.setAttr("loc.translateX", 2)
    scene.save_as(tmp_path / "saved.ma")


@pytest.mark.parametrize(
    "shares",
    [
        '-shd "displayLayers"',
        '-shd "displayLayers" -shd "shadingNetworks" -shd "renderLayersByName"',
        '-shd "renderLayersById"',
        "-srf",
    ],
)
def test_references_that_share_nodes_keep_what_they_share(
    shares: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """In both formats, and through conversion. Such a reference stays
    unloaded."""
    _write(tmp_path, "leaf", 'createNode transform -n "leaf";')
    lines = [_listed(1, "a", "leaf.ma"), _made("a", "leaf.ma")]
    lines = [line.replace(" -typ", f" {shares} -typ") for line in lines]
    top = _write(tmp_path, "top", *lines, _reference("a"))
    scene = py_maya_scene.parse(top)
    assert _loaded(scene) == {"aRN": False}
    assert "aRN" in caplog.text
    scene.save_as(tmp_path / "saved.ma")
    assert (tmp_path / "saved.ma").read_bytes() == top.read_bytes()
    scene.save_as(tmp_path / "top.mb")
    binary = py_maya_scene.parse(tmp_path / "top.mb", load_references=False)
    binary.save_as(tmp_path / "again.mb")
    assert (tmp_path / "again.mb").read_bytes() == (tmp_path / "top.mb").read_bytes()
    binary.save_as(tmp_path / "back.ma")
    back = (tmp_path / "back.ma").read_text(encoding="ascii")
    back = back.replace("\n\t\t", "")
    for line in lines:
        assert line in back


def test_a_broken_file_is_referenced_unloaded(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Measured in Maya 2025, which makes the reference node and an empty
    reference."""
    (tmp_path / "broken.ma").write_bytes(b"not a scene")
    _write(tmp_path, "leaf", 'createNode transform -n "leaf";')
    scene = py_maya_scene.parse(_write(tmp_path, "top", FIRST))
    cmds = scene.cmds
    broken = str(tmp_path / "broken.ma")
    cmds.file(broken, reference=True, namespace="b")
    assert cmds.ls(type="reference") == ["bRN"]
    assert "bRN" in caplog.text or "broken.ma" in caplog.text
    cmds.file(str(tmp_path / "leaf.ma"), reference=True, namespace="a")
    assert cmds.ls("*:leaf") == ["a:leaf"]
    with pytest.raises(RuntimeError):
        cmds.file(broken, loadReference="aRN")
    assert not cmds.ls("*:leaf")
    path = cmds.referenceQuery("aRN", filename=True, withoutCopyNumber=True)
    assert path == broken.replace("\\", "/")


@pytest.mark.parametrize("extension", FORMATS)
def test_curves_of_a_reference_are_baked(extension: str, tmp_path: Path) -> None:
    _write(
        tmp_path,
        "child",
        'createNode transform -n "leaf";',
        'createNode animCurveTL -n "leaf_translateX";',
        '\tsetAttr ".tan" 2;',
        '\tsetAttr -s 2 ".ktv[0:1]"  1 0 5 8;',
        'connectAttr "leaf_translateX.o" "leaf.tx";',
    )
    scene = py_maya_scene.parse(_write(tmp_path, "top", FIRST))
    cmds = scene.cmds
    cmds.file(str(tmp_path / "child.ma"), reference=True, namespace="a")
    assert cmds.bakeResults("a:leaf.translateX", time=(1, 5)) == 1
    baked = cmds.keyframe("a:leaf.translateX", query=True, valueChange=True)
    assert len(baked) == 5
    assert (baked[0], baked[-1]) == (0, 8)
    saved = tmp_path / f"saved.{extension}"
    scene.save_as(saved)
    again = py_maya_scene.parse(saved).cmds
    assert again.keyframe("a:leaf.translateX", query=True, valueChange=True) == baked


def test_duplicate_text_the_code_page_cannot_hold(tmp_path: Path) -> None:
    """A node of a `.mb`, whose text is UTF-8, copied into a `.ma`."""
    made = py_maya_scene.parse(_write(tmp_path, "made", FIRST))
    made.cmds.createNode("transform", name="tag")
    made.cmds.addAttr("tag", longName="note", dataType="string")
    made.save_as(tmp_path / "made.mb")
    source = py_maya_scene.parse(tmp_path / "made.mb")
    source.cmds.setAttr("tag.note", "\u65e5\u672c", type="string")
    source.save_as(tmp_path / "child.mb")
    cmds = py_maya_scene.parse(_write(tmp_path, "top", FIRST)).cmds
    cmds.file(str(tmp_path / "child.mb"), reference=True, namespace="a")
    before = cmds.ls()
    with pytest.raises(ValueError, match="cannot hold"):
        cmds.duplicate("a:tag")
    assert cmds.ls() == before


def test_a_connection_of_a_referenced_file_is_told(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "child",
        FIRST,
        'createNode transform -n "leaf";',
        'connectAttr "leaf.ty" "leaf.tx";',
    )
    cmds = py_maya_scene.parse(_write(tmp_path, "top", FIRST)).cmds
    cmds.file(str(tmp_path / "child.ma"), reference=True, namespace="a")
    cmds.createNode("transform", name="own")
    cmds.connectAttr("own.translateY", "own.translateX")
    with pytest.raises(RuntimeError, match=r"'own.translateY'\.$"):
        cmds.connectAttr("own.translateZ", "own.translateX")
    with pytest.raises(RuntimeError, match=r"'a:leaf.translateY' in a referenced"):
        cmds.connectAttr("own.translateZ", "a:leaf.translateX")
