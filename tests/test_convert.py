from __future__ import annotations

import json
import math
import re
import struct
from pathlib import Path
from typing import Callable, Iterator

import pytest

import py_maya_scene
from py_maya_scene.ascii.values import edits_words, mesh_words, strand_data_words
from py_maya_scene.binary import Chunk, GroupChunk, read_mb, walk
from py_maya_scene.binary import geometry as geo
from py_maya_scene.binary import scene_chunks as sc
from py_maya_scene.binary.plugin_data import StrandChannel, StrandData
from py_maya_scene.convert.common import is_mesh
from py_maya_scene.data.attribute_specs import ATTRIBUTE_SPECS
from py_maya_scene.data.node_types import (
    ATTRIBUTE_NAMES,
    FILE_ATTRIBUTES,
    PARENT_TYPES,
    TYPE_NAMES,
)
from py_maya_scene.mel import check_words
from py_maya_scene.models import Scene
from py_maya_scene.resolvers import schema
from py_maya_scene.storage.ma import AT_CODES, DT_TAGS, MESH_ATTRIBUTES
from py_maya_scene.storage.mb import MbScene

SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "models"
MB_FILES = sorted(SAMPLES.glob("*/*.mb"))
SCENE_FILES = sorted(SAMPLES.glob("*/*.m[ab]"))
GEOMETRY = {
    b"MESH": (geo.decode_mesh, geo.encode_mesh),
    b"NRBC": (geo.decode_nurbs_curve, geo.encode_nurbs_curve),
    b"NRBS": (geo.decode_nurbs_surface, geo.encode_nurbs_surface),
    b"LATT": (geo.decode_lattice, geo.encode_lattice),
}


def _id(path: Path) -> str:
    return path.relative_to(SAMPLES).as_posix()


def _chunks(data: bytes) -> list[tuple[GroupChunk, Chunk]]:
    found = []
    for group in read_mb(data).chunks:
        if isinstance(group, GroupChunk):
            for chunk in group.chunks:
                if isinstance(chunk, Chunk):
                    found.append((group, chunk))
    return found


def _binary(scene: Scene) -> bytes:
    return scene._convert("out.mb")._storage.to_bytes()


def _records(data: bytes, tags: tuple[bytes, ...]) -> dict[tuple[str, str], Chunk]:
    """The records of `.mb` bytes tagged `tags`, by node and attribute."""
    found = {}
    for group, chunk in _chunks(data):
        first = group.chunks[0]
        if chunk.tag in tags and isinstance(first, Chunk):
            name = sc.split_attribute(chunk.data)[0]
            found[(sc.decode_crea(first.data).name, name)] = chunk
    return found


def _meshes(scene: Scene) -> dict[tuple[str, str], geo.Mesh]:
    """The `MESH` records of `scene` converted to `.mb`, by node and attribute."""
    found = {}
    for key, chunk in _records(_binary(scene), (b"MESH",)).items():
        found[key] = geo.decode_mesh(sc.split_attribute(chunk.data)[2])
    return found


@pytest.mark.parametrize("path", MB_FILES, ids=_id)
def test_codecs_rebuild_the_bytes(path: Path) -> None:
    """Each chunk the converter decodes encodes back to Maya's bytes."""
    checked = 0
    for group, chunk in _chunks(path.read_bytes()):
        data = chunk.data
        if group.form_type in (b"FRDI", b"FREF"):
            with_depth = group.form_type == b"FRDI"
            reference = sc.decode_reference_chunk(data, with_depth)
            assert sc.encode_reference_chunk(reference, with_depth) == data
        elif chunk.tag == b"ATTR":
            assert sc.encode_attr(sc.decode_attr(data)) == data
        elif chunk.tag == b"PLUG":
            assert sc.encode_plugin(sc.decode_plugin(data)) == data
        elif chunk.tag == b"CREA":
            raw = sc.decode_crea(data).uuid
            assert sc.parse_uuid(sc.format_uuid(raw)) == raw
        elif chunk.tag in GEOMETRY:
            decode, encode = GEOMETRY[chunk.tag]
            raw = sc.split_attribute(data)[2]
            assert encode(decode(raw)) == raw  # ty: ignore[invalid-argument-type]
            if chunk.tag == b"NRBS":
                trim = geo.decode_nurbs_surface(raw).trim
                assert geo.encode_trim(geo.decode_trim(trim)) == trim
        elif chunk.tag == b"I64#":
            raw = sc.split_attribute(data)[2]
            assert sc.pack_numbers("q", sc.decode_int64s(raw)) == raw
        elif chunk.tag in (b"I32#", b"DBL#", b"PNT#", b"VEC#", b"MAT#", b"CMP#"):
            raw = sc.split_attribute(data)[2]
            if chunk.tag == b"CMP#":
                assert sc.decode_components(
                    sc.encode_components(sc.decode_components(raw))
                ) == sc.decode_components(raw)
            else:
                value = sc.decode_data(chunk.tag, raw)
                assert value is not None
                assert sc.encode_data(chunk.tag, value) == raw
        else:
            continue
        checked += 1
    assert checked


@pytest.mark.parametrize("path", MB_FILES, ids=_id)
def test_xform_matrices(path: Path) -> None:
    """Re-encoded `xform` matrices give back every field, the rotation
    quaternion included (Maya keeps a stale one for near-zero rotations)."""
    for _, chunk in _chunks(path.read_bytes()):
        if chunk.tag != b"MATR":
            continue
        raw = sc.split_attribute(chunk.data)[2]
        xform = sc.decode_data(b"MATR", raw)
        if not isinstance(xform, sc.Xform):
            continue
        again = sc.encode_data(b"MATR", xform)
        assert sc.decode_data(b"MATR", again) == xform
        if max(abs(r) for r in xform.rotate) > 1e-6:
            assert again[288:320] == pytest.approx(raw[288:320])


def _same(a: object, b: object) -> bool:
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        return a == pytest.approx(b, rel=1e-6, abs=1e-9)
    return a == b


def _state(scene: Scene) -> dict[str, object]:
    """What a scene holds, through the models, keyed for comparison."""
    state: dict[str, object] = {
        "info": scene.file_info,
        "units": scene.units,
        "connections": sorted(scene.connections),
        "references": [
            (r.path, r.namespace, r.node, r.depth, r.deferred, r.file_type)
            for r in scene.nested_references
        ],
    }
    for node in scene.nodes:
        key = node.name if node.is_default else node.path
        state[key] = (node.type, None if node.is_default else node.uuid)
        for attribute in node.attributes:
            root = attribute.name.split("[")[0]
            if is_mesh(node.type) and root in MESH_ATTRIBUTES | {"o", "ci"}:
                continue  # one MESH chunk in .mb, compared apart
            if node.type == "nurbsSurface" and root == "tf":
                continue  # in the cc record in .mb, compared apart
            try:
                value: object = attribute.value
            except (NotImplementedError, KeyError, ValueError):
                value = None
            flags = (attribute.locked, attribute.keyable, attribute.channel_box)
            state[f"{key}.{attribute.name}"] = (value, flags)
    return state


def _convert(path: Path) -> tuple[Scene, Scene]:
    scene = py_maya_scene.parse(path, load_references=False)
    return scene, scene._convert("out.ma" if path.suffix == ".mb" else "out.mb")


@pytest.mark.parametrize("path", SCENE_FILES, ids=_id)
def test_convert_keeps_the_scene(path: Path) -> None:
    """The converted scene holds the same nodes, UUIDs, values, flags,
    connections and references as the source."""
    source, converted = _convert(path)
    before, after = _state(source), _state(converted)
    assert before.keys() == after.keys()
    wrong = [(k, before[k], after[k]) for k in before if not _same(before[k], after[k])]
    assert wrong == []


@pytest.mark.parametrize("version", ["maya2022", "maya2025"])
def test_a_renaming_prefix_stays_one(version: str) -> None:
    """A reference made without a namespace converts as Maya writes it."""
    binary = SAMPLES / version / "refs_prefix.mb"
    text = binary.with_suffix(".ma")

    def references(data: bytes) -> list[tuple[bytes, bytes]]:
        found = []
        for group, chunk in _chunks(data):
            if group.form_type in (b"FRDI", b"FREF"):
                found.append((group.form_type, chunk.data))
        return found

    def statements(scene: Scene) -> list[list[str]]:
        document = scene._storage._document  # ty: ignore[missing-attribute]
        found = []
        for index in range(len(document)):
            if document.command(index) == "file":
                found.append([t.text for t in document.tokens(index)])
        return found

    made = _binary(py_maya_scene.parse(text, load_references=False))
    assert references(made) == references(binary.read_bytes())
    converted = py_maya_scene.parse(binary, load_references=False)._convert("out.ma")
    assert "-rpr" in statements(converted)[0]
    assert statements(converted) == statements(
        py_maya_scene.parse(text, load_references=False)
    )


@pytest.mark.parametrize("path", MB_FILES, ids=_id)
def test_round_trip_keeps_the_geometry(path: Path) -> None:
    """`.mb` to `.ma` and back gives the same geometry chunks, value for value."""
    source = MbScene(path.read_bytes())
    back = py_maya_scene.parse(path)._convert("out.ma")._convert("out.mb")._storage
    assert isinstance(back, MbScene)

    def geometry(storage: MbScene) -> dict[tuple[str, str], object]:
        found = {}
        for node in storage.nodes():
            for record in node.attributes():
                chunk = record._chunk  # ty: ignore[missing-attribute]
                if chunk.tag in GEOMETRY:
                    name, _, raw = sc.split_attribute(chunk.data)
                    # Maya names a mesh's MESH chunk o or ci and loads either
                    key = "mesh" if chunk.tag == b"MESH" else name
                    found[(node.name, key)] = GEOMETRY[chunk.tag][0](raw)
        return found

    expected, found = geometry(source), geometry(back)
    assert expected.keys() == found.keys()
    for key, value in expected.items():
        again = found[key]
        if isinstance(value, geo.Mesh):
            # `.ma` keeps the alpha of an alpha-only colour set, as Maya does
            sets = []
            for name, representation, colours, ids in value.colour_sets:
                if representation == 1:
                    colours = [c if i % 4 == 3 else 0.0 for i, c in enumerate(colours)]
                sets.append((name, representation, colours, ids))
            value = value._replace(colour_sets=sets)
        if isinstance(value, geo.Mesh) and not value.sections:
            # `.ma` holds component tags as `gtag` records only, and Maya's own
            # `.ma` to `.mb` puts them in the geometry too
            assert isinstance(again, geo.Mesh)
            again = again._replace(sections=b"")
        if isinstance(value, geo.Mesh):
            assert isinstance(again, geo.Mesh)
            value = value._replace(sections=_no_kind(value.sections))
            again = again._replace(sections=_no_kind(again.sections))
        if isinstance(value, geo.NurbsSurface) and isinstance(again, geo.NurbsSurface):
            # Trim curve points take a unit change, to the last bit
            value, again = _trims(value), _trims(again)
        assert _same(list(again), list(value)), key  # ty: ignore[invalid-argument-type]


def _no_kind(sections: bytes) -> bytes:
    """Component tags with those of no component as `.ma` writes them, which
    does not say what kind they were of."""
    tags = []
    for name, components in geo.decode_tags(sections):
        empty = re.fullmatch(rb"\x00{3}\x01CMD.\x00{4}", components)
        tags.append((name, bytes(4) if empty else components))
    return geo.encode_tags(tags)


def _trims(surface: geo.NurbsSurface) -> tuple[geo.NurbsSurface, list[geo.TrimFace]]:
    """The surface without its trim bytes, and its trim faces."""
    return surface._replace(trim=b""), geo.decode_trim(surface.trim)


def _array_values(data: bytes) -> dict[tuple[str, str], bytes]:
    found = {}
    for key, chunk in _records(data, (b"I64#", b"MAT#")).items():
        found[key] = chunk.data
    return found


@pytest.mark.parametrize("version", ["maya2022", "maya2025"])
def test_convert_array_values_as_maya(version: str) -> None:
    """Int64Array and matrixArray values of Maya's `.ma` give the records of
    Maya's `.mb`, which go to `.ma` and back unchanged."""
    path = SAMPLES / version / "arrays"
    maya = _array_values(path.with_suffix(".mb").read_bytes())
    assert len(maya) == 7
    assert _array_values(_binary(py_maya_scene.parse(path.with_suffix(".ma")))) == maya
    back = py_maya_scene.parse(path.with_suffix(".mb"))._convert("out.ma")
    assert _array_values(_binary(back)) == maya


def _surfaces(
    data: bytes,
) -> dict[tuple[str, str], tuple[geo.NurbsSurface, list[geo.TrimFace]]]:
    """The `NRBS` records of a `.mb`, with their trim faces decoded."""
    found = {}
    for key, chunk in _records(data, (b"NRBS",)).items():
        raw = sc.split_attribute(chunk.data)[2]
        found[key] = _trims(geo.decode_nurbs_surface(raw))
    return found


def _patched(tmp_path: Path, sample: str, old: bytes, new: bytes) -> Path:
    """A Maya 2025 fixture with `old` replaced once by `new`."""
    data = (SAMPLES / "maya2025" / sample).read_bytes()
    assert old in data
    path = tmp_path / sample
    path.write_bytes(data.replace(old, new, 1))
    return path


@pytest.mark.parametrize("version", ["maya2022", "maya2025"])
def test_convert_trims_as_maya(version: str) -> None:
    """The `cc` and `tf[n]` statements of Maya's `.ma` give the `NRBS`
    records of Maya's `.mb`, to the last bit of a unit change."""
    path = SAMPLES / version / "trims"
    maya = _surfaces(path.with_suffix(".mb").read_bytes())
    ours = _surfaces(_binary(py_maya_scene.parse(path.with_suffix(".ma"))))
    assert maya.keys() == ours.keys()
    faces = 0
    for key, surface in maya.items():
        assert _same(ours[key], surface), key
        faces += len(surface[1])
    assert faces == 7


def test_convert_keeps_trims_before_cc_flags(tmp_path: Path) -> None:
    """A flags-only `cc` statement after the trim faces leaves them on the surface."""
    marker = b'createNode transform -n "squareHole";'
    flags = b'\tsetAttr -l on ".cc";\n' + marker
    path = _patched(tmp_path, "trims.ma", marker, flags)
    surfaces = _surfaces(_binary(py_maya_scene.parse(path)))
    assert len(surfaces[("planarHoleShape", "cc")][1]) == 1


def test_trim_flipped_byte_is_refused() -> None:
    with pytest.raises(ValueError, match="flipped"):
        geo.decode_trim(b"T\x00\x00\x00\x01\x02\x00\x00\x00\x00")


def test_convert_refuses_trims_maya_drops(tmp_path: Path) -> None:
    """Maya's `.ma` keeps the trims of a surface shape's `cc` only."""
    storage = MbScene((SAMPLES / "maya2025" / "trims.mb").read_bytes())
    chunk = _first_chunk(storage, b"NRBS")
    _, flags, raw = sc.split_attribute(chunk.data)
    assert geo.decode_nurbs_surface(raw).trim != b"N"
    chunk.data = sc.join_attribute("cached", flags, raw)
    path = tmp_path / "trims.mb"
    path.write_bytes(storage.to_bytes())
    with pytest.raises(ValueError, match="trimmed"):
        py_maya_scene.parse(path)._convert("out.ma")


@pytest.mark.parametrize(
    "old, new, error",
    [
        (b'".tf[0]"', b'".tf[1]"', ValueError),
        (b'setAttr ".tf[0]"', b'setAttr -l on ".tf[0]"', NotImplementedError),
    ],
    ids=["out of order", "flags"],
)
def test_convert_refuses_damaged_trim_faces(
    old: bytes, new: bytes, error: type[Exception], tmp_path: Path
) -> None:
    path = _patched(tmp_path, "trims.ma", old, new)
    with pytest.raises(error):
        py_maya_scene.parse(path)._convert("out.mb")


EDITOR_TABS = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode nodeGraphEditorInfo -n "MayaNodeEditorSavedTabsInfo";
\tsetAttr ".tgi[0].tn" -type "string" "Untitled_1";
\tsetAttr ".tgi[0].ni[0].x" 12.5;
\tsetAttr ".tgi[0].ni[0].nvs" 18304;
createNode reference -n "aRN";
\tsetAttr ".phl[1]" -1.5;
\tsetAttr ".phl[2]" -type "TdataCompound" ;
\tsetAttr ".phl[3]" -type "matrix" 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1;
\tsetAttr ".phl[4]" 0;
createNode groupParts -n "groupParts1";
\tsetAttr ".ic" -type "componentList" ;
"""


def test_convert_places_gui_types_generic_values_and_empty_data(
    tmp_path: Path,
) -> None:
    """A node type of GUI Maya, generic attribute values, an empty data value,
    which Maya leaves out, and a component list with no count convert both
    ways."""
    path = tmp_path / "tabs.ma"
    path.write_bytes(EDITOR_TABS)
    binary = py_maya_scene.parse(path)._convert("out.mb")
    tabs = binary.node("MayaNodeEditorSavedTabsInfo")
    assert tabs.type == "nodeGraphEditorInfo"
    back = binary._convert("out.ma")
    for scene in (binary, back):
        tabs = scene.node("MayaNodeEditorSavedTabsInfo")
        assert tabs.attr("tgi[0].ni[0].x").value == 12.5
        assert tabs.attr("tgi[0].ni[0].nvs").value == 18304
    text = back._storage.to_bytes()
    assert b'setAttr ".phl[1]" -1.5;' in text
    assert b"phl[2]" not in text
    # Typed only by its own statement, not by the one before
    assert b'setAttr ".phl[4]" 0;' in text
    assert b'setAttr ".ic" -type "componentList" 0;' in text


SPLIT_RING = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode polySplitRing -n "split";
\tsetAttr ".ics" -type "componentList" 3 "e[5]" "e[1:2]" "e[5]";
"""


def test_convert_writes_a_component_list_entry_per_string(tmp_path: Path) -> None:
    """Maya stores a list it reads from `.ma` with one entry per string, so
    the order and a repeated range survive."""
    path = tmp_path / "ring.ma"
    path.write_bytes(SPLIT_RING)
    scene = py_maya_scene.parse(path)
    raws = [
        sc.split_attribute(chunk.data)[2]
        for _, chunk in _chunks(_binary(scene))
        if chunk.tag == b"CMP#"
    ]
    one_range = sc.encode_u32(1)
    entries = [
        b"CMDE" + one_range + sc.pack_numbers("I", pair)
        for pair in ((5, 5), (1, 2), (5, 5))
    ]
    assert raws == [sc.encode_u32(3) + b"".join(entries)]


CREASES = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "tri";
createNode mesh -n "triShape" -p "tri";
\tsetAttr -s 3 ".vt[0:2]"  0 0 0 1 0 0 0 1 0;
\tsetAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
\tsetAttr ".fc[0]" -type "polyFaces" f 3 0 1 2;
\tsetAttr ".cd" -type "dataPolyComponent" Index_Data Edge 3 0 1.9686407212598474e+69 1 -1.1402981987035009e-309 2 2 ;
"""  # fmt: skip


def test_convert_stores_out_of_range_creases_as_maya(tmp_path: Path) -> None:
    """Crease values beyond a 32-bit float become infinite and tiny ones
    zero, the bits Maya saves for them."""
    path = tmp_path / "creases.ma"
    path.write_bytes(CREASES)
    scene = py_maya_scene.parse(path)
    creases = _meshes(scene)[("triShape", "o")].edge_creases
    assert creases is not None
    assert creases.values == [math.inf, 0.0, 2.0]
    assert math.copysign(1.0, creases.values[1]) == -1.0
    text = scene._convert("out.mb")._convert("out.ma")._storage.to_bytes()
    assert b"0 inf 1 0 2 2" in text


NAMELESS_ENUM = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode network -n "holder";
\taddAttr -ci true -sn "noNames" -ln "noNames" -min 1000 -max -1 -at "enum";
"""
# Its ATTR as Maya 2022 and 2025 save it
NAMELESS_ENUM_ATTR = (
    bytes.fromhex("61454e4d00f8004e0000000100000000")
    + b"noNames\x00noNames\x00"
    + bytes.fromhex("00000000408f400000000000bff000000000000044424c450000000000000000")
)


def test_convert_places_enums_without_names(tmp_path: Path) -> None:
    """Maya leaves the names out of an enum added without `-en` and clears
    their flag."""
    attr = sc.decode_attr(NAMELESS_ENUM_ATTR)
    assert attr.enum_names is None
    assert (attr.minimum, attr.maximum, attr.default) == (1000, -1, 0)
    assert sc.decode_added_attribute(NAMELESS_ENUM_ATTR).default == 0
    path = tmp_path / "enum.ma"
    path.write_bytes(NAMELESS_ENUM)
    binary = py_maya_scene.parse(path)._convert("out.mb")
    attrs = [c.data for _, c in _chunks(binary._storage.to_bytes()) if c.tag == b"ATTR"]
    assert attrs == [NAMELESS_ENUM_ATTR]
    text = binary._convert("out.ma")._storage.to_bytes()
    assert b'-sn "noNames" -ln "noNames" -min 1000 -max -1 -at "enum";' in text


# addAttr statements and their ATTR, as Maya 2022 and 2025 save them
ADDED_TYPES = [
    (
        'addAttr -ci true -sn "at_floatAngle" -ln "at_floatAngle" -at "floatAngle"',
        (
            "6141474600f80048000000010000000061745f666c6f6174416e676c65006174"
            "5f666c6f6174416e676c65000000000044424c450000000000000000"
        ),
    ),
    (
        'addAttr -ci true -sn "at_floatLinear" -ln "at_floatLinear" -at "floatLinear"',
        (
            "614c4e4600f80048000000010000000061745f666c6f61744c696e6561720061"
            "745f666c6f61744c696e656172000000000044424c450000000000000000"
        ),
    ),
    (
        'addAttr -ci true -sn "at_long3" -ln "at_long3" -at "long3" -nc 3',
        (
            "614c493300f8005000000003000000044c4e473353525433464c543344424c33"
            "61745f6c6f6e67330061745f6c6f6e67330000000000"
        ),
    ),
    (
        'addAttr -ci true -uac -sn "at_reflectance" -ln "at_reflectance" -at "reflectance" -nc 3',
        (
            "6152544300f80450000000030000000552524742464c543344424c3353525433"
            "4c4e473361745f7265666c656374616e63650061745f7265666c656374616e63"
            "650000000000"
        ),
    ),
    (
        'addAttr -ci true -uac -sn "at_spectrum" -ln "at_spectrum" -at "spectrum" -nc 3',
        (
            "6153504d00f80450000000030000000553524742464c543344424c3353525433"
            "4c4e473361745f737065637472756d0061745f737065637472756d0000000000"
        ),
    ),
    (
        'addAttr -ci true -uac -sn "dt_reflectanceRGB" -ln "dt_reflectanceRGB" -dt "reflectanceRGB"',
        (
            "6154595000f80440000000015252474264745f7265666c656374616e63655247"
            "420064745f7265666c656374616e63655247420000000000"
        ),
    ),
    (
        'addAttr -ci true -uac -sn "dt_spectrumRGB" -ln "dt_spectrumRGB" -dt "spectrumRGB"',
        (
            "6154595000f80440000000015352474264745f737065637472756d5247420064"
            "745f737065637472756d5247420000000000"
        ),
    ),
    (
        'addAttr -ci true -sn "dt_Int64Array" -ln "dt_Int64Array" -dt "Int64Array"',
        (
            "6154595000f80040000000014936342364745f496e7436344172726179006474"
            "5f496e74363441727261790000000000"
        ),
    ),
    (
        'addAttr -ci true -sn "dt_matrixArray" -ln "dt_matrixArray" -dt "matrixArray"',
        (
            "6154595000f80040000000014d41542364745f6d617472697841727261790064"
            "745f6d617472697841727261790000000000"
        ),
    ),
    # An enum under a compound, its parent comes before its enum names
    (
        'addAttr -ci true -sn "picksA" -ln "picksA" -min 0 -max 1 -en "x:y" -at "enum" -p "picks"',
        (
            "61454e4d00f8026e00000001000000007069636b7341007069636b7341007069"
            "636b7300783a79000000000000000000000000003ff000000000000044424c45"
            "0000000000000000"
        ),
    ),
]


@pytest.mark.parametrize(
    "statement,attr", ADDED_TYPES, ids=[s.split('"')[-2] for s, _ in ADDED_TYPES]
)
def test_convert_places_every_added_attribute_type(
    statement: str, attr: str, tmp_path: Path
) -> None:
    """Every addAttr type converts to the ATTR Maya saves and back, the
    five type tags of reflectance and spectrum included."""
    data = bytes.fromhex(attr)
    name = statement.split('-ln "')[1].split('"')[0]
    assert sc.decode_attr(data).long_name == name
    path = tmp_path / "added.ma"
    path.write_bytes(
        b'//Maya ASCII 2022 scene\nrequires maya "2022";\n'
        b"currentUnit -l centimeter -a degree -t film;\n"
        b'createNode network -n "holder";\n\t' + statement.encode() + b";\n"
    )
    binary = py_maya_scene.parse(path)._convert("out.mb")
    attrs = [c.data for _, c in _chunks(binary._storage.to_bytes()) if c.tag == b"ATTR"]
    assert attrs == [data]
    assert (
        b"\t" + statement.encode() + b";"
        in binary._convert("out.ma")._storage.to_bytes()
    )


def test_added_attribute_kinds_match_in_both_formats(tmp_path: Path) -> None:
    """Every addAttr type gets the same kind in `.ma` and in its `.mb`, and
    typed attributes outside the spec kinds get `data`."""
    lines = [
        b'//Maya ASCII 2022 scene\nrequires maya "2022";\n'
        b"currentUnit -l centimeter -a degree -t film;\n"
        b'createNode network -n "holder";\n'
    ]
    for name in AT_CODES:
        count = " -nc 1" if name == "compound" else ""
        lines.append(f'\taddAttr -sn "at_{name}" -at "{name}"{count};\n'.encode())
    lines.append(b'\taddAttr -sn "child" -at "double" -p "at_compound";\n')
    for name in DT_TAGS:
        lines.append(f'\taddAttr -sn "dt_{name}" -dt "{name}";\n'.encode())
    path = tmp_path / "kinds.ma"
    path.write_bytes(b"".join(lines))
    text = py_maya_scene.parse(path)
    binary = text._convert("out.mb")
    kinds = {}
    for added in text.node("holder")._record.added_attributes():
        kinds[added.long_name] = added.kind
    binary_kinds = {}
    for added in binary.node("holder")._record.added_attributes():
        binary_kinds[added.long_name] = added.kind
    assert binary_kinds == kinds
    assert kinds["dt_float3"] == kinds["dt_matrixArray"] == "data"
    assert kinds["dt_doubleArray"] == "doubleArray"
    assert kinds["dt_floatArray"] == "floatArray"
    assert kinds["at_reflectance"] == "float3"


TYPED_VALUES = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode network -n "typedValues";
\taddAttr -ci true -sn "long3" -ln "long3" -at "long3" -nc 3;
\taddAttr -ci true -sn "long3x" -ln "long3x" -at "long" -p "long3";
\taddAttr -ci true -sn "long3y" -ln "long3y" -at "long" -p "long3";
\taddAttr -ci true -sn "long3z" -ln "long3z" -at "long" -p "long3";
\taddAttr -ci true -uac -sn "reflectance" -ln "reflectance" -at "reflectance" -nc 3;
\taddAttr -ci true -sn "reflectancer" -ln "reflectancer" -at "float" -p "reflectance";
\taddAttr -ci true -sn "reflectanceg" -ln "reflectanceg" -at "float" -p "reflectance";
\taddAttr -ci true -sn "reflectanceb" -ln "reflectanceb" -at "float" -p "reflectance";
\taddAttr -ci true -sn "fAngle" -ln "fAngle" -at "floatAngle";
\taddAttr -ci true -uac -sn "dtspectrumRGB" -ln "dtspectrumRGB" -dt "spectrumRGB";
\tsetAttr ".long3" -type "long3" 1 -2 3 ;
\tsetAttr ".reflectance" -type "reflectanceRGB" 0.30000001 0 0 ;
\tsetAttr ".fAngle" 30.500001417922253;
\tsetAttr ".dtspectrumRGB" -type "spectrumRGB" 0.40000001 0.5 0.60000002 ;
"""
# Their values as Maya 2022 and 2025 save them
TYPED_VALUE_BYTES = {
    "long3": (b"LNG3", "00000001fffffffe00000003"),
    "reflectance": (b"RRGB", "3e99999a0000000000000000"),
    "fAngle": (b"DBLE", "3fe108cf60000000"),
    "dtspectrumRGB": (b"SRGB", "3ecccccd3f0000003f19999a"),
}


def test_convert_places_values_of_the_added_types(tmp_path: Path) -> None:
    """Values of long3, reflectance, spectrum and float angle attributes
    convert to the chunks Maya saves and back."""
    path = tmp_path / "typed.ma"
    path.write_bytes(TYPED_VALUES)
    binary = py_maya_scene.parse(path)._convert("out.mb")
    found = {}
    for _, chunk in _chunks(binary._storage.to_bytes()):
        if chunk.tag in (b"LNG3", b"RRGB", b"SRGB", b"DBLE"):
            name, _, raw = sc.split_attribute(chunk.data)
            found[name] = (chunk.tag, raw.hex())
    assert found == TYPED_VALUE_BYTES
    text = binary._convert("out.ma")._storage.to_bytes()
    assert b'\tsetAttr ".reflectance" -type "reflectanceRGB" 0.3 0 0;' in text
    assert b'\tsetAttr ".fAngle" 30.500002;' in text


MILLIMETRES = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l millimeter -a degree -t film;
createNode network -n "unitValues";
\taddAttr -ci true -m -sn "fl" -ln "floatLinear" -at "floatLinear";
\taddAttr -ci true -m -sn "fa" -ln "floatAngle" -at "floatAngle";
\tsetAttr -s 4 ".fl[0:3]" 0.003 0.0167 0.030400001 0.044100001;
\tsetAttr -s 4 ".fa[0:3]" 0.30000001 1.6700001 3.04 4.4099998;
"""
# What Maya 2022 and 2025 store for them when they save the scene as .mb
MILLIMETRE_VALUES = {
    "fl[0:3]": ["0x1.3a92a4p-12", "0x1.b5c7ccp-10", "0x1.8e757ap-9", "0x1.210386p-8"],
    "fa[0:3]": ["0x1.57254ep-8", "0x1.dd8b6p-6", "0x1.b2a6b6p-5", "0x1.3b43dep-4"],
}


def test_convert_scales_32_bit_values_as_maya(tmp_path: Path) -> None:
    """Maya rounds a 32-bit number to a float as it reads it, scales it,
    then rounds it again, even when it stores a double."""
    path = tmp_path / "millimetres.ma"
    path.write_bytes(MILLIMETRES)
    binary = py_maya_scene.parse(path)._convert("out.mb")
    found = {}
    for _, chunk in _chunks(binary._storage.to_bytes()):
        if chunk.tag == b"DBLE":
            name, flags, raw = sc.split_attribute(chunk.data)
            decoded = sc.decode_numbers(chunk.tag, flags, raw, [None])
            assert decoded is not None
            found[name] = [n.hex() for n in decoded[0]]
    expected = {}
    for name, values in MILLIMETRE_VALUES.items():
        expected[name] = [float.fromhex(v).hex() for v in values]
    assert found == expected


INTERNAL_UNITS = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a radian -t film;
createNode network -n "unitValues";
\taddAttr -ci true -m -sn "dl" -ln "doubleLinear" -at "doubleLinear";
\taddAttr -ci true -m -sn "da" -ln "doubleAngle" -at "doubleAngle";
\tsetAttr -s 2 ".dl[0:1]" 0.00304 0.00441;
\tsetAttr -s 2 ".da[0:1]" 0.19652407377456155 0.4117231705454624;
"""


def test_convert_writes_lengths_and_angles_as_maya(tmp_path: Path) -> None:
    """Maya multiplies lengths and angles by the inverse of their unit when
    it writes `.ma`, which can differ from a division in the last bit. The
    values are ones Maya 2022 and 2025 hold, the texts those they write in
    millimetres and degrees."""
    path = tmp_path / "internal.ma"
    path.write_bytes(INTERNAL_UNITS)
    binary = py_maya_scene.parse(path)._convert("out.mb")
    for chunk in binary._storage._header.chunks:
        if chunk.tag == b"LUNI":
            chunk.data = sc.encode_text("mm")
        elif chunk.tag == b"AUNI":
            chunk.data = sc.encode_text("deg")
    text = binary._convert("out.ma")._storage.to_bytes()
    assert b" 0.030400000000000003 0.0441;" in text
    assert b" 11.260000000000003 23.590000000000007;" in text


@pytest.mark.parametrize(
    "version,edit", [("2022", b"1 |l:refCube "), ("2025", b'1 "|l:refCube" ')]
)
def test_convert_quotes_edit_nodes_as_maya(version: str, edit: bytes) -> None:
    """Maya 2024 and later quote the node of an addAttr reference edit."""
    path = SAMPLES / f"maya{version}" / "longstrings.mb"
    assert edit in py_maya_scene.parse(path)._convert("out.ma")._storage.to_bytes()


SPARSE_PINS = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "pinPlane";
createNode mesh -n "pinPlaneShape" -p "pinPlane";
\tsetAttr -s 3 ".uvst";
\tsetAttr ".uvst[0].uvsn" -type "string" "map1";
\tsetAttr -s 4 ".uvst[0].uvsp[0:3]" -type "float2" 0 0 1 0 0 1 1 1;
\tsetAttr ".uvst[2].uvsn" -type "string" "third";
\tsetAttr -s 4 ".uvst[2].uvsp[0:3]" -type "float2" 0 0 1 0 0 1 1 1;
\tsetAttr ".cuvs" -type "string" "map1";
\tsetAttr -s 4 ".vt[0:3]"  -0.5 0 0.5 0.5 0 0.5 -0.5 0 -0.5 0.5 0 -0.5;
\tsetAttr -s 4 ".ed[0:3]"  0 1 0 0 2 0 1 3 0 2 3 0;
\tsetAttr -ch 4 ".fc[0]" -type "polyFaces" f 4 0 2 -4 -2 mu 0 4 0 1 3 2 mu 2 4 0 1 3 2;
\tsetAttr -s 2 ".pd";
\tsetAttr ".pd[0]" -type "dataPolyComponent" Index_Data UV 1 0 1 ;
\tsetAttr ".pd[1]" -type "dataPolyComponent" Index_Data UV 1 1 0.5 ;
"""  # fmt: skip


def test_convert_loads_pins_onto_the_uv_sets_in_turn(tmp_path: Path) -> None:
    """`pd` counts UV sets in turn whatever their `uvst` index, and Maya
    loads the blocks that hold pins onto the sets in turn."""
    path = tmp_path / "pins.ma"
    path.write_bytes(SPARSE_PINS)
    scene = py_maya_scene.parse(path)
    key = ("pinPlaneShape", "o")
    expected = [
        geo.ComponentData(2, [0], [1.0]),
        geo.ComponentData(2, [1], [0.5]),
    ]
    assert _meshes(scene)[key].pins == expected
    back = scene._convert("out.mb")._convert("out.ma")
    assert _meshes(back)[key].pins == expected
    path.write_bytes(SPARSE_PINS.replace(b"Index_Data UV 1 0 1 ", b"Index_Data UV 0 "))
    assert _meshes(py_maya_scene.parse(path))[key].pins == expected[1:]


OTHER_MESHES = b"""//Maya ASCII 2022 scene
requires maya "2022";
requires -nodeType "bulletRigidCollection" "bullet" "May  2 2024";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "grease";
createNode greasePlaneRenderShape -n "greaseShape" -p "grease";
\tsetAttr -s 3 ".vt[0:2]"  0 0 0 1 0 0 0 1 0;
\tsetAttr -s 3 ".ed[0:2]"  0 1 0 1 2 0 2 0 0;
\tsetAttr ".fc[0]" -type "polyFaces" f 3 0 1 2;
createNode transform -n "transform1";
createNode bulletRigidCollection -n "collection" -p "transform1";
\tsetAttr ".o" -type "mesh"
\t\t"verts" 3 0 0 0 2 0 0 0 2 0
\t\t"edges" 3 0 1 0 1 2 0 2 0 0
\t\t"faces" 1 3 0 1 2;
"""  # fmt: skip


def test_convert_places_mesh_subtypes_and_other_types_meshes(tmp_path: Path) -> None:
    """A mesh subtype keeps its geometry statements, and a mesh attribute
    named `o` on another type is a mesh value, as Maya writes them."""
    path = tmp_path / "other_meshes.ma"
    path.write_bytes(OTHER_MESHES)
    scene = py_maya_scene.parse(path)
    points = {key: mesh.points for key, mesh in _meshes(scene).items()}
    assert points == {
        ("greaseShape", "o"): [0, 0, 0, 1, 0, 0, 0, 1, 0],
        ("collection", "o"): [0, 0, 0, 2, 0, 0, 0, 2, 0],
    }
    text = scene._convert("out.mb")._convert("out.ma")._storage.to_bytes()
    assert b'\tsetAttr -s 3 ".vt[0:2]" 0 0 0 1 0 0 0 1 0;' in text
    assert b'\tsetAttr ".o" -type "mesh" \n\t\t"verts" 3 0 0 0 2 0 0 0 2 0' in text


LOCKS = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode network -n "unpublishedOnly";
\tlockNode -l 0 -lu 1;
createNode network -n "both";
\tlockNode -l 1 -lu 1;
createNode network -n "locked";
\tlockNode -l 1 ;
"""


def test_convert_keeps_node_locks(tmp_path: Path) -> None:
    """The lock and lock unpublished bits of `CREA` move apart, as Maya
    writes them."""
    path = tmp_path / "locks.ma"
    path.write_bytes(LOCKS)
    binary = py_maya_scene.parse(path)._convert("out.mb")
    flags = {}
    for _, chunk in _chunks(binary._storage.to_bytes()):
        if chunk.tag == b"CREA":
            crea = sc.decode_crea(chunk.data)
            flags[crea.name] = crea.flags & 0x50
    assert flags == {"unpublishedOnly": 0x40, "both": 0x50, "locked": 0x10}
    text = binary._convert("out.ma")._storage.to_bytes()
    locks = [line for line in text.splitlines() if line.startswith(b"\tlockNode")]
    assert locks == [
        b"\tlockNode -l 0 -lu 1;",
        b"\tlockNode -l 1 -lu 1;",
        b"\tlockNode -l 1 ;",
    ]


EDITED = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "first";
createNode transform -n "last";
"""


def test_convert_places_records_added_by_edits(tmp_path: Path) -> None:
    path = tmp_path / "edited.ma"
    path.write_bytes(EDITED)
    scene = py_maya_scene.parse(path)
    scene.node("first").attr("tx").value = 2.0
    scene.node("last").attr("ty").value = 3.0
    binary = scene._convert("out.mb")
    assert binary.node("first").attr("tx").value == 2.0
    assert binary.node("last").attr("ty").value == 3.0
    assert binary.node("last").attr("tx").value == 0.0


TYPE_FIRST = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "noted";
\taddAttr -ci true -sn "nt" -ln "notes" -dt "string";
\tsetAttr -type "string" ".nt" "first note";
"""


def test_convert_reads_the_type_before_the_attribute(tmp_path: Path) -> None:
    """Scripts may write `setAttr -type` before the attribute, Maya after it."""
    path = tmp_path / "type_first.ma"
    path.write_bytes(TYPE_FIRST)
    binary = py_maya_scene.parse(path)._convert("out.mb")
    assert binary.node("noted").attr("notes").value == "first note"


MESH_VALUE = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l millimeter -a degree -t film;
createNode network -n "holder";
\taddAttr -ci true -sn "md" -ln "md" -dt "mesh";
\tsetAttr ".md" -type "mesh"
\t\t"verts" 4 0 0 0 10 0 0 10 10 0 0 10 0
\t\t"edges" 4 0 1 0 1 2 1 2 3 0 3 0 0
\t\t"faces" 1 4 0 1 2 -1
\t\t"normals" 4 0 0 1 0 0 1 1e+20 1e+20 1e+20 0 0 1
\t\t"uvMaps" 2 1
\t\t"mi" "map1"
\t\t"uv" 4 0 0 1 0 1 1 0 1
\t\t"fv" 4 0 1 2 3
\t\t"mi" "second"
\t\t"uv" 0
\t\t"colorMaps" 1 0
\t\t"mi" "colorSet1"
\t\t"cc" 1 1 0 0 1
\t\t"fv" 4 0 0 -1 -1
\t\t"creaseEdges" 1 1 2
\t\t"e" 2 0 1
\t\t"cr" 2 1.5 2
\t\t"creaseVerts" 1 1 3
\t\t"v" 1 3
\t\t"cr" 1 0.5
\t\t"holeFaces" 1 1 1
\t\t"f" 1 0
\t\t"pinUVs" 1 1 2
\t\t"uv" 2 0 1
\t\t"pin" 2 1 0.5

\t\t"gtag" 1
\t\t"corner" 2 "vtx[0:1]" "vtx[3]";
"""  # fmt: skip
# The grammar of Maya 2019 and earlier
OLD_MESH_VALUE = b"""//Maya ASCII 2018ff09 scene
requires maya "2018ff09";
currentUnit -l centimeter -a degree -t film;
createNode network -n "holder";
\taddAttr -ci true -sn "md" -ln "md" -dt "mesh";
\tsetAttr ".md" -type "mesh"


\t\t"v"\t3
\t\t0\t0\t0
\t\t1\t0\t0
\t\t0\t1\t0

\t\t"vt"\t3
\t\t0\t0
\t\t1\t0
\t\t0\t1

\t\t"e"\t3
\t\t0\t1\t"hard"
\t\t1\t2\t"smooth"
\t\t2\t0\t"hard"

\t\t"face"
\t\t"l"\t3\t0\t1\t-3
\t\t"lt"\t3\t0\t1\t2\t;
"""  # fmt: skip


@pytest.mark.parametrize("text", [MESH_VALUE, OLD_MESH_VALUE], ids=["2022", "2019"])
def test_convert_reads_and_writes_mesh_values(text: bytes, tmp_path: Path) -> None:
    """Mesh data values of both grammars become the `MESH` record Maya loads
    from them, and the same record again once written back as `.ma`."""
    path = tmp_path / "mesh_value.ma"
    path.write_bytes(text)
    scene = py_maya_scene.parse(path)
    mesh = _meshes(scene)[("holder", "md")]
    back = scene._convert("out.mb")._convert("out.ma")
    assert _meshes(back)[("holder", "md")] == mesh
    written = back._storage.to_bytes()
    if text == OLD_MESH_VALUE:
        assert mesh.points == [0, 0, 0, 1, 0, 0, 0, 1, 0]
        assert mesh.edges == [geo.HARD, 1, 1, 2, 2 | geo.HARD, 0]
        assert mesh.faces[-1] == 2 | geo.REVERSED | geo.LOOP_END | geo.FACE_END
        assert mesh.uv_sets == [("map1", [0, 0, 1, 0, 0, 1], [0, 1, 2])]
        assert b'"lt"\t3\t0\t1\t2\t;' in written
        return
    assert mesh.points == pytest.approx([0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0])
    assert mesh.edges == [geo.HARD, 1, 1, 2, 2 | geo.HARD, 3, 3 | geo.HARD, 0]
    assert mesh.faces == [0, 1, 2, 0 | geo.REVERSED | geo.LOOP_END | geo.FACE_END]
    assert mesh.normals_flag == 1
    assert mesh.current_uv == 1
    assert [(n, ids) for n, _, ids in mesh.uv_sets] == [
        ("map1", [0, 1, 2, 3]),
        ("second", []),
    ]
    assert mesh.colour_sets == [("colorSet1", 4, [1, 0, 0, 1], [0, 0, -1, -1])]
    assert mesh.edge_creases == geo.ComponentData(2, [0, 1], [1.5, 2.0])
    assert mesh.vertex_creases == geo.ComponentData(3, [3], [0.5])
    assert mesh.invisible_faces == geo.ComponentData(1, [0], None)
    assert mesh.pins == [geo.ComponentData(2, [0, 1], [1.0, 0.5])]
    tags = geo.decode_tags(mesh.sections)
    assert [(n, sc.decode_components(c)) for n, c in tags] == [
        ("corner", ["vtx[0:1]", "vtx[3]"])
    ]
    with pytest.raises(ValueError, match="cut short"):
        geo.decode_tags(mesh.sections[:-4])
    assert b'"verts" 4 0 0 0 10 0 0 10 10 0 0 10 0' in written


def test_convert_reads_and_writes_the_empty_mesh_value(tmp_path: Path) -> None:
    """Maya writes the value of an empty mesh with no `"faces"`."""
    head, _, _ = MESH_VALUE.partition(b'\t\t"verts"')
    path = tmp_path / "empty.ma"
    path.write_bytes(head + b'\t\t"verts" 0\n\t\t"edges" 0;\n')
    scene = py_maya_scene.parse(path)
    back = scene._convert("out.mb")._convert("out.ma")
    empty = _meshes(scene)[("holder", "md")]
    assert (empty.points, empty.edges, empty.faces) == ([], [], [])
    assert _meshes(back)[("holder", "md")] == empty
    assert b'"verts" 0\n\t\t"edges" 0;' in back._storage.to_bytes()


def test_convert_refuses_mesh_values_with_holes(tmp_path: Path) -> None:
    """Maya writes the holes of a face after it but loads them as faces."""
    head, _, _ = MESH_VALUE.partition(b'\t\t"verts"')
    path = tmp_path / "holes.ma"
    path.write_bytes(
        head
        + b'\t\t"verts" 8 0 0 0 9 0 0 9 9 0 0 9 0 3 3 0 6 3 0 6 6 0 3 6 0\n'
        + b'\t\t"edges" 8 0 1 0 1 2 0 2 3 0 3 0 0 4 5 0 5 6 0 6 7 0 7 4 0\n'
        + b'\t\t"faces" 1 4 0 1 2 3 4 4 5 6 7;\n'
    )
    with pytest.raises(NotImplementedError):
        py_maya_scene.parse(path)._convert("out.mb")


HOLED_SHAPE = b"""//Maya ASCII 2022 scene
requires maya "2022";
currentUnit -l centimeter -a degree -t film;
createNode transform -n "t";
createNode mesh -n "tShape" -p "t";
\tsetAttr -s 8 ".vt[0:7]" 0 0 0 9 0 0 9 9 0 0 9 0 3 3 0 6 3 0 6 6 0 3 6 0;
\tsetAttr -s 8 ".ed[0:7]" 0 1 0 1 2 0 2 3 0 3 0 0 4 5 0 5 6 0 6 7 0 7 4 0;
\tsetAttr ".fc[0]" -type "polyFaces" f 4 0 1 2 3 h 4 4 5 6 7;
"""  # fmt: skip


def test_convert_refuses_mesh_value_holes_to_ma(tmp_path: Path) -> None:
    """Maya reads one loop per face, so a mesh value's face with a hole has
    no `.ma` text that reads back."""
    path = tmp_path / "holed.ma"
    path.write_bytes(HOLED_SHAPE)
    mesh = _meshes(py_maya_scene.parse(path))[("tShape", "o")]
    with pytest.raises(ValueError):
        mesh_words(mesh, 1.0, "2022", "holed")


PLUGIN_SCENE = b"""//Maya ASCII 2022 scene
requires maya "2022";
requires -nodeType "testPluginNode" "testPlugin" "1.0";
currentUnit -l millimeter -a degree -t ntsc;
createNode testPluginNode -n "probe";
\tsetAttr -l on ".amt" 3.5;
\tsetAttr ".ang" 30;
\tsetAttr ".ofs" 12.5;
\tsetAttr ".dly" 4;
\tsetAttr ".cpth" -type "string" "C:/cache/probe.abc";
"""
# A type as `scripts/mayapy/dump_schema.py` dumps it, attributes trimmed
PLUGIN_DUMP = {
    "maya": "2022",
    "plugins": [],
    "default_nodes": {},
    "types": {
        "testPluginNode": {
            "id": "0007f7fe",
            "inherited": ["THdependNode"],
            "abstract": False,
            "attributes": [
                ["amount", "amt", "kNumericAttribute", False, False, None,
                 {"default": 1.0, "keyable": True, "numeric": "kFloat", "storable": True}],
                ["angle", "ang", "kDoubleAngleAttribute", False, False, None,
                 {"default": 0.0, "storable": True, "unit": "kAngle"}],
                ["offset", "ofs", "kDoubleLinearAttribute", False, False, None,
                 {"default": 0.0, "storable": True, "unit": "kDistance"}],
                ["delay", "dly", "kTimeAttribute", False, False, None,
                 {"default": 0.0, "storable": True, "unit": "kTime"}],
                ["cachePath", "cpth", "kTypedAttribute", True, False, None,
                 {"data": "kString", "default": None, "storable": True}],
            ],
        }
    },
}  # fmt: skip


@pytest.fixture
def type_tables() -> Iterator[None]:
    """Gives back the tables `add_node_types` changes in place."""
    tables = [
        TYPE_NAMES,
        schema.TYPE_IDS,
        schema.DATA_TYPE_IDS,
        PARENT_TYPES,
        ATTRIBUTE_SPECS,
        ATTRIBUTE_NAMES,
        FILE_ATTRIBUTES,
    ]
    saved = [dict(table) for table in tables]
    yield
    for table, before in zip(tables, saved):
        table.clear()
        table.update(before)
    schema._clear_caches()


@pytest.mark.usefixtures("type_tables")
def test_convert_places_plugin_nodes_once_their_types_are_added(
    tmp_path: Path,
) -> None:
    """A plugin node type a `.ma` names converts once a schema dump gives its
    type id and attributes, its numbers in the scene's units."""
    path = tmp_path / "plugin.ma"
    path.write_bytes(PLUGIN_SCENE)
    with pytest.raises(NotImplementedError):
        py_maya_scene.parse(path)._convert("out.mb")
    dump = tmp_path / "plugins.json"
    dump.write_text(json.dumps(PLUGIN_DUMP), encoding="ascii")
    assert py_maya_scene.add_node_types(dump) == ["testPluginNode"]
    assert py_maya_scene.add_node_types(dump) == []
    binary = py_maya_scene.parse(path)._convert("out.mb")
    assert binary.node("probe").type == "testPluginNode"
    assert any(p.name == "testPlugin" for p in binary.plugins)
    for scene in (py_maya_scene.parse(path), binary, binary._convert("out.ma")):
        (plugin,) = scene.plugins
        assert plugin.requires == ' -nodeType "testPluginNode"'
    for scene in (binary, binary._convert("out.ma")):
        probe = scene.node("probe")
        assert probe.attr("amt").value == 3.5
        assert probe.attr("amt").locked
        assert probe.attr("ang").value == pytest.approx(30)
        assert probe.attr("ofs").value == pytest.approx(12.5)
        assert probe.attr("dly").value == pytest.approx(4)
        assert [d.path for d in scene.dependencies()] == ["C:/cache/probe.abc"]


@pytest.mark.usefixtures("type_tables")
@pytest.mark.parametrize("type_id", ["100000000", "-1"])
def test_add_node_types_refuses_ids_beyond_four_bytes(
    type_id: str, tmp_path: Path
) -> None:
    dump = json.loads(json.dumps(PLUGIN_DUMP))
    dump["types"]["testPluginNode"]["id"] = type_id
    path = tmp_path / "plugins.json"
    path.write_text(json.dumps(dump), encoding="ascii")
    with pytest.raises(ValueError):
        py_maya_scene.add_node_types(path)
    assert "testPluginNode" not in schema.TYPE_IDS


GROOM_SCENE = b"""//Maya ASCII 2018ff09 scene
requires maya "2018ff09";
requires -nodeType "testGroomNode" -dataType "pgYetiMayaData" -dataType "pgYetiMayaStrandData" "testGroom" "1.0";
currentUnit -l centimeter -a degree -t film;
createNode testGroomNode -n "groom";
\tsetAttr ".xml" -type "pgYetiMayaData" "PD94bWw/Pg==";
\tsetAttr ".pds" -type "pgYetiMayaStrandData" PGYS10 groom 2 P 2 1 2 0.5 -1.25 3 1e-05 0 -0 id 0 0 2 7 -3;
"""
GROOM_DUMP = {
    "types": {
        "testGroomNode": {
            "id": "0007f7fd",
            "inherited": ["THdependNode"],
            "attributes": [
                ["xmlData", "xml", "kTypedAttribute", False, False, None,
                 {"data": "kPlugin", "storable": True}],
                ["strands", "pds", "kTypedAttribute", False, False, None,
                 {"data": "kPlugin", "storable": True}],
            ],
        }
    },
}  # fmt: skip
GROOM_DATA_TYPES = {"pgYetiMayaData": "0007f7fb", "pgYetiMayaStrandData": "0007f7fc"}


def _add_groom_types(tmp_path: Path) -> list[str]:
    dump = tmp_path / "plugins.json"
    dump.write_text(
        json.dumps({**GROOM_DUMP, "data_types": GROOM_DATA_TYPES}), encoding="ascii"
    )
    return py_maya_scene.add_node_types(dump)


@pytest.mark.usefixtures("type_tables")
def test_convert_places_yeti_data_once_its_type_ids_are_added(tmp_path: Path) -> None:
    """Yeti's XML and strand data convert once a dump gives the ids of their
    data types, the strands in little-endian words and floats."""
    path = tmp_path / "groom.ma"
    path.write_bytes(GROOM_SCENE)
    dump = tmp_path / "plugins.json"
    dump.write_text(json.dumps(GROOM_DUMP), encoding="ascii")
    py_maya_scene.add_node_types(dump)
    with pytest.raises(NotImplementedError):
        py_maya_scene.parse(path)._convert("out.mb")
    assert _add_groom_types(tmp_path) == []
    binary = py_maya_scene.parse(path)._convert("out.mb")
    (plugin,) = binary.plugins
    assert plugin.node_types == ["testGroomNode"]
    (chunk,) = binary._storage._header_chunks(b"PLUG")
    listed = sc.decode_plugin(chunk.data).node_types
    assert list(listed.values()) == ["testGroomNode", *GROOM_DATA_TYPES]
    values = {}
    for group, chunk in _chunks(binary._storage.to_bytes()):
        if group.form_type == bytes.fromhex("0007f7fd") and chunk.tag != b"CREA":
            name, flags, raw = sc.split_attribute(chunk.data)
            values[name] = (chunk.tag, flags, raw)
    assert values["xml"] == (bytes.fromhex("0007f7fb"), 0x00, b"PD94bWw/Pg==")
    strands = b"".join(
        [
            struct.pack("<I", 6) + b"PGYS10" + struct.pack("<I", 5) + b"groom",
            struct.pack("<I", 2),
            struct.pack("<I", 1) + b"P" + struct.pack("<iiI", 2, 1, 2),
            struct.pack("<6f", 0.5, -1.25, 3, 1e-05, 0, -0.0),
            struct.pack("<I", 2) + b"id" + struct.pack("<iiI", 0, 0, 2),
            struct.pack("<2i", 7, -3),
        ]
    )
    assert values["pds"] == (bytes.fromhex("0007f7fc"), 0x20, strands)
    for scene in (binary, py_maya_scene.parse(path)):
        with pytest.raises(NotImplementedError):
            scene.node("groom").attr("pds").value  # noqa: B018
    text = binary._convert("out.ma")._storage.to_bytes()
    for line in GROOM_SCENE.splitlines()[-2:]:
        assert line in text


@pytest.mark.usefixtures("type_tables")
def test_convert_finds_data_types_plug_leaves_out(tmp_path: Path) -> None:
    """Maya saving without the plugin lists no data type in `PLUG`, the
    dump's ids place the values both ways all the same."""
    path = tmp_path / "groom.ma"
    flags = b' -dataType "pgYetiMayaData" -dataType "pgYetiMayaStrandData"'
    path.write_bytes(GROOM_SCENE.replace(flags, b""))
    _add_groom_types(tmp_path)
    binary = py_maya_scene.parse(path)._convert("out.mb")
    (chunk,) = binary._storage._header_chunks(b"PLUG")
    assert list(sc.decode_plugin(chunk.data).node_types.values()) == ["testGroomNode"]
    text = binary._convert("out.ma")._storage.to_bytes()
    for line in GROOM_SCENE.splitlines()[-2:]:
        assert line in text


# Words that would not read back as one bare word
_NOT_WORDS = ["", "a b", "a;b", '"q"', "//c", "(", "+"]


@pytest.mark.parametrize("name", _NOT_WORDS)
def test_strand_words_must_read_back(name: str) -> None:
    channel = StrandChannel(name, 1, 0, [1.0])
    with pytest.raises(ValueError):
        strand_data_words(StrandData("PGYS10", "groom", [channel]))
    with pytest.raises(ValueError):
        strand_data_words(StrandData("PGYS10", name, []))


@pytest.mark.parametrize("name", _NOT_WORDS)
def test_bare_edit_words_must_read_back(name: str) -> None:
    """Maya 2018 to 2022 write the node of an addAttr edit as a bare word."""
    edit = sc.ReferenceEdit(1, None, [name, "note", "nt", ""])
    edits = sc.ReferenceEdits("aRN", [[("aRN", [edit])], []])
    assert edits_words(edits, "2024")
    with pytest.raises(ValueError):
        edits_words(edits, "2022")


@pytest.mark.parametrize(
    "text", [' -nodeType "a";x', '  -nodeType "a"', ' "a" + "b"', ' ( "a"', " -nt\t(a)"]
)
def test_requires_words_must_read_back(text: str) -> None:
    check_words(' -nodeType "a b" -dataType "c" (a)')
    with pytest.raises(ValueError):
        check_words(text)


@pytest.mark.parametrize(
    "words",
    [
        "PGYS10 groom 1 P 2 1 2 0 0 0 0 0",
        "PGYS10 groom 1 P 2 1 1 0 0 0 0",
        "PGYS10 groom 1 P 3 0 1 0",
        "PGYS10 groom 1 id 0 0 1 0.5",
        "PGYS10 groom 2 P 1 0 1 0",
        "PGYS10 groom 1 P 1 0 1 1e39",
        "PGYS10 groom -1",
    ],
)
@pytest.mark.usefixtures("type_tables")
def test_convert_refuses_damaged_strand_data(words: str, tmp_path: Path) -> None:
    path = tmp_path / "groom.ma"
    lines = GROOM_SCENE.splitlines()
    lines[-1] = (
        b'\tsetAttr ".pds" -type "pgYetiMayaStrandData" ' + words.encode() + b";"
    )
    path.write_bytes(b"\n".join(lines) + b"\n")
    _add_groom_types(tmp_path)
    with pytest.raises(ValueError):
        py_maya_scene.parse(path)._convert("out.mb")


LAYERED = b"""//Maya ASCII 2025ff03 scene
requires maya "2025ff03";
currentUnit -l centimeter -a degree -t film;
createNode layeredTexture -n "layers";
\tsetAttr ".cs[0:1].c" -type "float3" 1 0 0 0 1 0;
"""


def test_typed_values_count_every_range(tmp_path: Path) -> None:
    """A typed value under a range of compound elements holds a value per
    element, the range not being the last part of its name."""
    path = tmp_path / "layered.ma"
    path.write_bytes(LAYERED)
    converted = py_maya_scene.parse(path)._convert("out.mb")
    raws = [
        sc.split_attribute(chunk.data)[2]
        for _, chunk in _chunks(converted._storage.to_bytes())
        if chunk.tag == b"FLT3"
    ]
    assert [len(raw) for raw in raws] == [24]
    path.write_bytes(LAYERED.replace(b"0 1 0;", b"0 1;"))
    with pytest.raises(ValueError):
        py_maya_scene.parse(path)._convert("out.mb")


@pytest.mark.usefixtures("type_tables")
@pytest.mark.parametrize(
    "text",
    [
        "[]",
        "{}",
        '{"types": null}',
        '{"types": []}',
        '{"types": {"x": 1}}',
        '{"types": {}, "data_types": {"x": 1}}',
        '{"types": {}, "data_types": {"x": "100000000"}}',
    ],
)
def test_add_node_types_refuses_other_json(text: str, tmp_path: Path) -> None:
    dump = tmp_path / "plugins.json"
    dump.write_text(text, encoding="ascii")
    with pytest.raises(ValueError):
        py_maya_scene.add_node_types(dump)


@pytest.mark.parametrize("ext", ["mb", "ma"])
@pytest.mark.parametrize(
    "name,saved",
    [
        ("a.MA", "ma"),
        ("a.Mb", "mb"),
        ("a.mb.bak", "mb"),
        ("a.ma.bak", "ma"),
        ("a.ma.mb", "mb"),
        ("a.mb.ma", "ma"),
        ("a.bak", None),
        ("a", None),
    ],
)
def test_save_picks_the_format_from_the_last_extension(
    ext: str, name: str, saved: str | None, tmp_path: Path
) -> None:
    path = SAMPLES / "maya2025" / f"units.{ext}"
    scene = py_maya_scene.parse(path)
    scene.save_as(tmp_path / name)
    data = (tmp_path / name).read_bytes()
    if saved in (None, ext):
        assert data == path.read_bytes()
    else:
        assert data.startswith(b"//Maya" if saved == "ma" else b"FOR8")
    assert scene.path == tmp_path / name


@pytest.mark.parametrize("ext,other", [("mb", "ma"), ("ma", "mb")])
def test_saves_follow_the_format_of_the_last_save(
    ext: str, other: str, tmp_path: Path
) -> None:
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / f"units.{ext}")
    scene.save_as(tmp_path / f"a.{other}")
    scene.node("lightLinker1").attr("slnk").locked = True
    scene.save_as(tmp_path / "b.bak")
    saved = py_maya_scene.parse(tmp_path / "b.bak")
    assert saved._format == f".{other}"
    assert saved.node("lightLinker1").attr("slnk").locked
    scene.save_as(tmp_path / f"c.{ext}")
    scene.save_as(tmp_path / "d.bak")
    assert py_maya_scene.parse(tmp_path / "d.bak")._format == f".{ext}"


def _first_chunk(storage: MbScene, tag: bytes) -> Chunk:
    for _, chunk in walk(storage._root):
        if isinstance(chunk, Chunk) and chunk.tag == tag:
            return chunk
    raise AssertionError(tag)


def _replace(tag: bytes, data: bytes) -> Callable[[MbScene], None]:
    return lambda storage: setattr(_first_chunk(storage, tag), "data", data)


def _add_plugin(requires: str, node_types: dict[int, str]) -> Callable[[MbScene], None]:
    plugin = sc.Plugin("aPlugin", "1.0", requires, node_types)
    chunk = Chunk(b"PLUG", sc.encode_plugin(plugin))
    return lambda storage: storage._header.chunks.append(chunk)


def _renamed_value(storage: MbScene) -> None:
    chunk = _first_chunk(storage, b"DBLE")
    _, flags, raw = sc.split_attribute(chunk.data)
    chunk.data = sc.join_attribute("", flags, raw)


def _nul_string(storage: MbScene) -> None:
    chunk = _first_chunk(storage, b"STR ")
    name, flags, _ = sc.split_attribute(chunk.data)
    chunk.data = sc.join_attribute(name, flags, b"a\x00b\x00")


def _short_double3(storage: MbScene) -> None:
    chunk = _first_chunk(storage, b"DBL3")
    chunk.data = chunk.data[:-8]


def _double2_tag(storage: MbScene) -> None:
    _first_chunk(storage, b"DBL3").tag = b"DBL2"


def _rational_byte(storage: MbScene) -> None:
    chunk = _first_chunk(storage, b"NRBC")
    name, flags, raw = sc.split_attribute(chunk.data)
    chunk.data = sc.join_attribute(name, flags, raw[:12] + b"\x02" + raw[13:])


# Damaged `.mb` headers, names and values that would write a `.ma` Maya reads
# otherwise, or that would not convert back
_DAMAGED_MB: list[tuple[str, Callable[[MbScene], None]]] = [
    ("linear unit", _replace(b"LUNI", b"parsec")),
    ("time unit", _replace(b"TUNI", b"0fps")),
    ("date", _replace(b"CHNG", b"today\nx")),
    ("version", _replace(b"VERS", b"2025\nx")),
    ("default node name", _replace(b"SLCT", b":time1 x;y")),
    ("unknown default node", _replace(b"SLCT", b":parsec")),
    ("requires", _add_plugin(' -nodeType "a";x', {})),
    ("plugin type name", _add_plugin("", {schema.TYPE_IDS["transform"]: "a b"})),
    ("attribute name", _renamed_value),
    ("NUL in a string", _nul_string),
    ("short double3", _short_double3),
    ("double2 of 3 numbers", _double2_tag),
    ("rational byte", _rational_byte),
]  # fmt: skip


@pytest.mark.parametrize(
    "damage", [d for _, d in _DAMAGED_MB], ids=[n for n, _ in _DAMAGED_MB]
)
def test_convert_refuses_damaged_mb(
    damage: Callable[[MbScene], None], tmp_path: Path
) -> None:
    storage = MbScene((SAMPLES / "maya2025" / "geometry.mb").read_bytes())
    damage(storage)
    path = tmp_path / "damaged.mb"
    path.write_bytes(storage.to_bytes())
    with pytest.raises(ValueError):
        py_maya_scene.parse(path)._convert("out.ma")


# Damaged `.ma` statements that would write a `.mb` Maya reads otherwise
_DAMAGED_MA = [
    ("linear unit", b"-l centimeter", b"-l parsec"),
    ("quoted default node", b"select -ne :time1;", b'select -ne ":time1";'),
    ("NUL in an edit", b'"|renamedGrp|e:refCube"', b'"|renamedGrp|e:ref\x00Cube"'),
    ("attribute of no node", b'setAttr ".', b'setAttr "9.'),
    ("empty attribute name", b'setAttr ".', b'setAttr "..'),
]


@pytest.mark.parametrize(
    "old, new", [d[1:] for d in _DAMAGED_MA], ids=[d[0] for d in _DAMAGED_MA]
)
def test_convert_refuses_damaged_ma(old: bytes, new: bytes, tmp_path: Path) -> None:
    data = (SAMPLES / "maya2025" / "refedits_renamed.ma").read_bytes()
    assert old in data
    path = tmp_path / "damaged.ma"
    path.write_bytes(data.replace(old, new, 1))
    with pytest.raises(ValueError):
        py_maya_scene.parse(path)._convert("out.mb")


def test_convert_keeps_what_follows_the_last_header(tmp_path: Path) -> None:
    """A file whose trailer is missing loses nothing."""
    storage = MbScene((SAMPLES / "maya2025" / "units.mb").read_bytes())
    storage._root.chunks.remove(storage._trailer)
    path = tmp_path / "no_trailer.mb"
    path.write_bytes(storage.to_bytes())
    scene = py_maya_scene.parse(path)
    assert len(scene._convert("out.ma").connections) == len(scene.connections) > 0


def _mesh(edges: list[int], current_uv: int) -> geo.Mesh:
    uv_sets: list[geo.UVSet] = [("map1", [], [])]
    return geo.Mesh(
        [], edges, [], [], 0, current_uv, uv_sets, 0, [], None, None, None, [], b""
    )


_EDIT = sc.ReferenceEdit(5, -1, ["", "", "", ""])
# Numbers the `.mb` words cannot hold
_OUT_OF_RANGE: list[tuple[str, Callable[[], object]]] = [
    ("component index", lambda: sc.encode_components(["vtx[-1]"])),
    ("sparse index", lambda: sc.encode_sparse([[(-3, 0.5)]])),
    ("short", lambda: sc.encode_numbers(b"SRT2", [70000.0, 0.0], ["short", "short"])),
    ("float", lambda: sc.encode_numbers(b"FLT2", [1e39, 0.0], ["double", "double"])),
    ("infinite long", lambda: sc.encode_number(b"LNG2", "long", math.inf)),
    ("infinite time", lambda: sc.encode_number(b"DBLE", "time", math.inf)),
    ("int32 rounded", lambda: sc.encode_data(b"I32#", [2147483647.6])),
    ("lattice division", lambda: geo.encode_lattice(geo.Lattice((70000, 2, 2), []))),
    ("mesh edge", lambda: geo.encode_mesh(_mesh([-5, 1], 0))),
    ("mesh current set", lambda: geo.encode_mesh(_mesh([], -1))),
    ("attr children", lambda: sc.encode_attr(sc.Attr(b"aCPD", bytes(4), -1, b"", "a", "a"))),
    ("reference depth", lambda: sc.encode_reference_chunk(sc.ReferenceChunk(-1, "a.ma", "a", 1, False, "aRN", "", "mayaAscii"), True)),
    ("edit side", lambda: sc.encode_reference_edits(sc.ReferenceEdits("aRN", [[("a:b", [_EDIT])], []]))),
    ("xform rotate order", lambda: sc.xform_from_numbers([0.0] * 6 + [7.0] + [0.0] * 30)),
]  # fmt: skip


@pytest.mark.parametrize(
    "encode", [e for _, e in _OUT_OF_RANGE], ids=[n for n, _ in _OUT_OF_RANGE]
)
def test_out_of_range_numbers_are_refused(encode: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        encode()
