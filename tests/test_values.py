from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import pytest

from py_maya_scene.ascii import Document
from py_maya_scene.ascii.values import (
    component_data_words,
    curve_words,
    edits_words,
    int64_words,
    lattice_words,
    matrix_words,
    mesh_words,
    poly_faces_words,
    read_array,
    read_component_data,
    read_curve,
    read_edits,
    read_int64s,
    read_lattice,
    read_matrix,
    read_mesh,
    read_poly_faces,
    read_sparse,
    read_strings,
    read_surface,
    read_trim_face,
    strings_words,
    surface_words,
    trim_face_words,
)
from py_maya_scene.binary import geometry as geo
from py_maya_scene.binary.scene_chunks import encode_components, float32_or_infinity
from py_maya_scene.mel import float_literal, number
from py_maya_scene.storage.ma import MaScene, SetAttr

SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "models"
MA_FILES = sorted(SAMPLES.glob("*/*.ma"))
# `dataPolyComponent` component word > kind
COMPONENT_KINDS = {"Edge": 2, "Vertex": 3, "UV": 2, "Face": 1}


def _id(path: Path) -> str:
    return path.relative_to(SAMPLES).as_posix()


def _written(
    document: Document, value_type: str, texts: list[str], linear: float, version: str
) -> str | None:
    """`texts` read then written back, None for the types read elsewhere."""
    if value_type in ("stringArray", "componentList", "attributeAlias"):
        return strings_words(read_strings(document, texts), texts[:1] == ["{"])
    if value_type == "matrix":
        return matrix_words(read_matrix(texts))
    if value_type == "Int64Array":
        return int64_words(read_int64s(texts, ""), "")
    if value_type == "dataReferenceEdits":
        return edits_words(read_edits(document, texts)[0], version)
    if value_type == "nurbsCurve":
        return curve_words(read_curve(document, texts, linear), linear)
    if value_type == "nurbsSurface":
        return surface_words(read_surface(document, texts, linear), linear)
    if value_type == "nurbsTrimface":
        return trim_face_words(read_trim_face(texts, linear), linear)
    if value_type == "lattice":
        return lattice_words(read_lattice(texts))
    if value_type == "mesh":
        mesh = read_mesh(document, texts, linear, "")
        return mesh_words(mesh, linear, version, "")
    if value_type == "dataPolyComponent":
        block = read_component_data(texts, COMPONENT_KINDS[texts[1]])
        return component_data_words(texts[1], block)
    if value_type == "polyFaces":
        uv_order = sorted({int(texts[i + 1]) for i, t in enumerate(texts) if t == "mu"})
        colour_order = sorted(
            {int(texts[i + 1]) for i, t in enumerate(texts) if t == "mc"}
        )
        faces, uv_ids, colour_ids = read_poly_faces(texts, uv_order, colour_order)
        uv_sets: list[geo.UVSet] = [("", [], ids) for ids in uv_ids]
        colour_sets: list[geo.ColourSet] = [("", 4, [], ids) for ids in colour_ids]
        mesh = geo.Mesh(
            [], [], faces, [], 0, 0, uv_sets, 0, colour_sets, None, None, None, [], b""
        )
        words = []
        for face in poly_faces_words(mesh, list(uv_order), list(colour_order)):
            words += face
        return " ".join(words)
    return None


def _same(ours: list[str], maya: list[str]) -> bool:
    """Whether the words are Maya's, numbers equal or written as the same
    32-bit float, or one double step apart after a unit change."""
    if len(ours) != len(maya):
        return False
    for text, maya_text in zip(ours, maya):
        if text == maya_text:
            continue
        try:
            value, maya_value = number(text), number(maya_text)
        except ValueError:
            return False
        if math.isclose(value, maya_value, rel_tol=4.5e-16):
            continue
        if text != float_literal(float32_or_infinity(maya_value)):
            return False
    return True


@pytest.mark.parametrize("path", MA_FILES, ids=_id)
def test_values_write_back_maya_words(path: Path) -> None:
    """Each typed value Maya wrote reads, then writes back the same words."""
    scene = MaScene(path.read_bytes())
    document = scene._document
    linear = scene.units.centimetres
    for index in range(document.parsed):
        if document.command(index) != "setAttr":
            continue
        statement = SetAttr(document, document.tokens(index))
        value_type, positions = statement.value()
        if value_type is None:
            continue
        texts = [statement.tokens[p].text for p in positions]
        written = _written(document, value_type, texts, linear, scene.version)
        if written is None:
            continue
        line = document.encode(f"setAttr {written};")
        ours = [t.text for t in Document(line.encode("latin-1")).tokens(0)[1:]]
        assert _same(ours, texts), f"{statement.name} {value_type}"


def test_curve_keeps_its_component_tags() -> None:
    words = '1 1 0 no 3 2 0 1 2 0 0 0 1 0 0 "gtag" 1 "tip" 1 "cv[1]"'
    curve = read_curve(_DOCUMENT, words.split(), 1.0)
    assert geo.decode_tags(curve.sections) == [
        ("tip", encode_components(["cv[1]"], True))
    ]
    assert geo.decode_nurbs_curve(geo.encode_nurbs_curve(curve)) == curve
    assert curve_words(curve, 1.0).split() == words.split()
    with pytest.raises(ValueError):
        geo.decode_nurbs_curve(geo.encode_nurbs_curve(curve)[:-1])


@pytest.mark.parametrize("texts", [["0", "-1"], ["2", "0", "1"]])
def test_sparse_list_with_bad_count_is_refused(texts: list[str]) -> None:
    with pytest.raises(ValueError):
        read_sparse(texts)


_DOCUMENT = Document(b'requires maya "2025";')
# Values cut short, with counts that disagree with their words, or with words left over
_DAMAGED: list[tuple[str, Callable[[], object]]] = [
    ("curve cut", lambda: read_curve(_DOCUMENT, ["3", "1", "0", "no", "3"], 1.0)),
    ("curve points", lambda: read_curve(_DOCUMENT, ["1", "1", "0", "no", "3", "2", "0", "1", "2", "0", "0", "0"], 1.0)),
    ("curve dimension", lambda: read_curve(_DOCUMENT, ["1", "1", "0", "no", "0", "2", "0", "1", "0"], 1.0)),
    ("curve rational word", lambda: read_curve(_DOCUMENT, ["1", "1", "0", "true", "1", "2", "0", "1", "2", "0", "1"], 1.0)),
    ("trim face flipped word", lambda: read_trim_face(["true", "0"], 1.0)),
    ("surface cut", lambda: read_surface(_DOCUMENT, ["3", "3", "0", "0", "no", "2"], 1.0)),
    ("lattice cut", lambda: read_lattice(["2", "2"])),
    ("lattice points", lambda: read_lattice(["2", "2", "2", "8", "0", "0", "0"])),
    ("lattice left over", lambda: read_lattice(["2", "2", "2", "1", "0", "0", "0", "5"])),
    ("component data cut", lambda: read_component_data(["Index_Data", "Edge"], 2)),
    ("component data count", lambda: read_component_data(["Index_Data", "Edge", "2", "0", "1"], 2)),
    ("faces cut", lambda: read_poly_faces(["f"], [0], [])),
    ("faces short mu", lambda: read_poly_faces(["f", "3", "0", "1", "2", "mu", "0", "2", "5", "6"], [0], [])),
    ("matrix", lambda: read_matrix(["1"] * 15)),
    ("xform", lambda: read_matrix(['"xform"'] + ["0"] * 36)),
    ("strings count", lambda: read_strings(_DOCUMENT, ["2", '"a"'])),
    ("strings left over", lambda: read_strings(_DOCUMENT, ["1", '"a"', '"b"'])),
    ("array count", lambda: read_array(["3", "1", "2"], 1)),
    ("int64 odd halves", lambda: read_int64s(["3", "1", "2", "5"], "n.a")),
    ("int64 half beyond 32 bits", lambda: read_int64s(["2", "4294967296", "0"], "n.a")),
    ("int64 half below 32 bits", lambda: read_int64s(["2", "-2147483649", "0"], "n.a")),
    # Maya reads the low half as signed, so this is -2147483648
    ("int64 low top bit", lambda: read_int64s(["2", "2147483648", "0"], "n.a")),
    ("mesh cut", lambda: read_mesh(_DOCUMENT, ['"verts"', "0", '"edges"'], 1.0, "m.i")),
    ("mesh count", lambda: read_mesh(_DOCUMENT, ['"verts"', "-1"], 1.0, "m.i")),
]  # fmt: skip


@pytest.mark.parametrize("read", [r for _, r in _DAMAGED], ids=[n for n, _ in _DAMAGED])
def test_damaged_value_words_are_refused(read: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        read()


def test_int64_words() -> None:
    """Each number as its unsigned low then high half. A number whose low
    half has its top bit set and whose high half is not all ones reads back
    otherwise in Maya, so it is refused."""
    values = [1, -1, -(1 << 31), -(1 << 63), 0x7FFFFFFF7FFFFFFF]
    words = int64_words(values, "n.a")
    assert words == (
        "10 1 0 4294967295 4294967295 2147483648 4294967295 0 2147483648"
        " 2147483647 2147483647"
    )
    assert read_int64s(words.split(), "n.a") == values
    assert int64_words([], "n.a") == "0"
    assert read_int64s(["0"], "n.a") == []
    with pytest.raises(ValueError):
        int64_words([(1 << 32) + (1 << 31)], "n.a")


# Mesh values with no UV set in the pre-2022 grammar, with no "vt" and no "lt".
# Maya 2022 and 2025 read them with no UV set and store them as our conversion does
_OLD_NO_UV = [
    ['"v"', "0", '"e"', "0"],
    ['"v"', "3", "0", "0", "0", "1", "0", "0", "0", "1", "0",
     '"e"', "3", "0", "1", '"smooth"', "1", "2", '"smooth"', "2", "0", '"smooth"',
     '"face"', '"l"', "3", "0", "1", "2"],
]  # fmt: skip


@pytest.mark.parametrize("texts", _OLD_NO_UV, ids=["empty", "face"])
def test_old_mesh_value_with_no_uv_set(texts: list[str]) -> None:
    mesh = read_mesh(_DOCUMENT, texts, 1.0, "m.i")
    assert mesh.uv_sets == []
    assert mesh_words(mesh, 1.0, "2018ff09", "m.i").split() == texts
