from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

import pytest

import py_maya_scene
from py_maya_scene.data.node_types import DEFAULT_NODES
from py_maya_scene.metadata import ContentTable, path_crc
from py_maya_scene.models import Scene

SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "models"
MB_FILES = sorted(SAMPLES.glob("*/*.mb"))
SCENE_FILES = sorted(SAMPLES.glob("*/*.m[ab]"))
FORMATS = ["mb", "ma"]


def _id(path: Path) -> str:
    return path.relative_to(SAMPLES).as_posix()


def _renamer(scene: Scene) -> Callable[[str], str]:
    """Prefix every name the file gives (nodes, namespaces), as a whole name."""
    names = {n.name.rsplit(":", 1)[-1] for n in scene.nodes if not n.is_default}
    names |= {r.namespace for r in scene.references + scene.nested_references}
    names -= set(DEFAULT_NODES)
    pattern = re.compile(
        r"(?<![A-Za-z0-9_])("
        + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
        + r")(?![A-Za-z0-9_])"
    )
    return lambda text: pattern.sub(lambda m: "z" + m.group(1), text)


def _plug(rename: Callable[[str], str], plug: str) -> str:
    node, dot, attribute = plug.partition(".")
    return rename(node) + dot + attribute


def _names(scene: Scene) -> dict:
    """The names a replace must map, the same in both formats of a scene."""
    return {
        "nodes": [n.paths for n in scene.nodes],
        "connections": [(c.source, c.destination) for c in scene.connections],
        "references": [
            (r.path, r.namespace, r.node)
            for r in scene.references + scene.nested_references
        ],
        "edits": [
            (edits.owner, [node for node, _ in edits.all_edits()])
            for _, edits in scene.reference_edits()
        ],
        "rows": [
            (row.node, row.path)
            for row in ContentTable(scene._storage.metadata() or "").rows
        ],
    }


def _view(scene: Scene) -> dict:
    """What a replace must map: names, plugs, references, edits, content rows."""
    view = _names(scene)
    view["nodes"] = [(n.paths, [a.name for a in n.attributes]) for n in scene.nodes]
    return view


@pytest.mark.parametrize("path", SCENE_FILES, ids=_id)
def test_identity_keeps_every_byte(path: Path) -> None:
    scene = py_maya_scene.parse(path, load_references=False)
    assert scene.replace_strings(lambda text: text) == 0
    assert scene._storage.to_bytes() == path.read_bytes()


@pytest.mark.parametrize("path", SCENE_FILES, ids=_id)
def test_names_change_everywhere_alike(path: Path, tmp_path: Path) -> None:
    scene = py_maya_scene.parse(path, load_references=False)
    rename = _renamer(scene)
    before = _view(scene)
    assert scene.replace_strings(rename) > 0
    scene.save_as(tmp_path / path.name)
    after = _view(py_maya_scene.parse(tmp_path / path.name, load_references=False))

    assert after["nodes"] == [
        ([rename(p) for p in paths], attributes)
        for paths, attributes in before["nodes"]
    ]
    assert after["connections"] == [
        (_plug(rename, s), _plug(rename, d)) for s, d in before["connections"]
    ]
    assert after["references"] == [tuple(map(rename, r)) for r in before["references"]]
    assert after["edits"] == [
        (rename(owner), [rename(n) for n in nodes]) for owner, nodes in before["edits"]
    ]
    assert after["rows"] == [(rename(n), rename(p)) for n, p in before["rows"]]


@pytest.mark.parametrize("path", MB_FILES, ids=_id)
def test_both_formats_change_alike(path: Path) -> None:
    binary = py_maya_scene.parse(path)
    text = py_maya_scene.parse(path.with_suffix(".ma"))
    rename = _renamer(binary)
    binary.replace_strings(rename)
    text.replace_strings(rename)
    assert _names(text) == _names(binary)


@pytest.mark.parametrize("ext", FORMATS)
def test_content_table_crcs_follow(ext: str, tmp_path: Path) -> None:
    path = SAMPLES / "maya2024" / f"deps.{ext}"
    scene = py_maya_scene.parse(path)
    scene.replace_strings(lambda text: text.replace("textures", "maps"))
    scene.save_as(tmp_path / f"out.{ext}")
    rows = ContentTable(
        py_maya_scene.parse(tmp_path / f"out.{ext}")._storage.metadata() or ""
    ).rows
    assert any("maps" in row.path for row in rows)
    for row in rows:
        assert row._tokens[3] == str(path_crc(row.path))


@pytest.mark.parametrize("ext", FORMATS)
@pytest.mark.parametrize("new", ["", "a b", "1abc", "a|b"])
def test_names_rename_refuses(new: str, ext: str) -> None:
    """A node name `rename` refuses is refused before anything is written:
    Maya drops nodes named `""` with their children and connections."""
    scene = py_maya_scene.parse(SAMPLES / "maya2024" / f"names.{ext}")
    before = scene._storage.to_bytes()
    node = next(n for n in scene.nodes if n.is_dag and n.name not in DEFAULT_NODES)
    with pytest.raises(ValueError):
        scene.replace_strings(lambda text: new if text == node.name else text)
    assert scene._storage.to_bytes() == before


@pytest.mark.parametrize("path", sorted(SAMPLES.glob("*/longstrings.m[ab]")), ids=_id)
def test_long_string_values_change(path: Path, tmp_path: Path) -> None:
    """A `.ma` file holds a long string as several literals joined."""
    scene = py_maya_scene.parse(path)
    old = scene.node("noteHolder").attr("longNote").value
    assert scene.replace_strings(lambda text: "new " + old if text == old else text)
    scene.save_as(tmp_path / path.name)
    saved = py_maya_scene.parse(tmp_path / path.name)
    assert saved.node("noteHolder").attr("longNote").value == "new " + old


def test_ma_refuses_a_bare_word_it_cannot_write() -> None:
    """Maya 2022 writes the node of an addAttr edit with no quotes."""
    path = SAMPLES / "maya2022" / "refedits.ma"
    scene = py_maya_scene.parse(path, load_references=False)
    with pytest.raises(ValueError):
        scene.replace_strings(lambda text: text.replace("refCube", "ref Cube"))
    assert scene._storage.to_bytes() == path.read_bytes()


def test_ma_refuses_what_its_code_page_cannot_hold() -> None:
    """A `.mb` file holds any text, a `.ma` file what its code page has."""
    path = SAMPLES / "maya2024" / "names.ma"

    def replace(text: str) -> str:
        return "mayaĀ" if text == "maya" else text

    scene = py_maya_scene.parse(path)
    with pytest.raises(ValueError):
        scene.replace_strings(replace)
    assert scene._storage.to_bytes() == path.read_bytes()
    assert py_maya_scene.parse(path.with_suffix(".mb")).replace_strings(replace) > 0
