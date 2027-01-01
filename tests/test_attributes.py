from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

import py_maya_scene
from py_maya_scene.binary.scene_chunks import (
    LOCKED_BIT,
    SIZE_FLAG,
    Xform,
    split_attribute,
)
from py_maya_scene.models import Scene

SAMPLES = Path(__file__).resolve().parent.parent / "samples" / "models"
UNITS = [
    SAMPLES / version / f"units.{ext}"
    for version in ("maya2022", "maya2025")
    for ext in ("mb", "ma")
]
FLAGS = [
    SAMPLES / version / f"flags.{ext}"
    for version in ("maya2022", "maya2025")
    for ext in ("mb", "ma")
]


def _id(path: Path) -> str:
    return path.relative_to(SAMPLES).as_posix()


def _value(scene: Scene, path: str) -> object:
    node, _, name = path.partition(".")
    return scene.node(node).attr(name).value


def _set(scene: Scene, path: str, value: object) -> None:
    node, _, name = path.partition(".")
    scene.node(node).attr(name).value = value


def _flat(value: object) -> list[object]:
    """`getAttr` gives `[(x, y, z)]` for a compound, attributes give `(x, y, z)`."""
    if isinstance(value, (list, tuple)):
        flat: list[object] = []
        for item in value:
            flat.extend(_flat(item))
        return flat
    return [value]


def _same(mine: object, maya: object) -> bool:
    ours, theirs = _flat(mine), _flat(maya)
    if len(ours) != len(theirs):
        return False
    for a, b in zip(ours, theirs):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if a != pytest.approx(b, rel=1e-6, abs=1e-9):
                return False
        elif a != b:
            return False
    return True


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_matches_maya(path: Path) -> None:
    """Every value and flag an attribute gives is what Maya's `getAttr` gave
    for the same file (`dump_scene.py`), but for driven attributes and what
    attributes refuse to answer."""
    compared, wrong = _compare_with_maya(path)
    assert compared > 4500
    assert wrong == []


@pytest.mark.parametrize("path", FLAGS, ids=_id)
def test_flags_match_maya(path: Path) -> None:
    """Keyable and channel box, which Maya keeps exclusive, on numbers,
    compounds, strings, matrices and multis."""
    compared, wrong = _compare_with_maya(path)
    assert compared > 1000
    assert wrong == []


@pytest.mark.parametrize("path", FLAGS, ids=_id)
def test_converted_flags_match_maya(path: Path) -> None:
    converted = py_maya_scene.parse(path)._convert(
        "out.ma" if path.suffix == ".mb" else "out.mb"
    )
    compared, wrong = _compare_with_maya(path, converted)
    assert compared > 1000
    assert wrong == []


@pytest.mark.parametrize("version", ["maya2022", "maya2025"])
def test_converted_flag_bytes_match_maya(version: str) -> None:
    """`.ma` to `.mb` gives the flag bytes of Maya's own `.mb`, size records
    included."""
    converted = py_maya_scene.parse(SAMPLES / version / "flags.ma")._convert("out.mb")
    maya = py_maya_scene.parse(SAMPLES / version / "flags.mb")
    for name in ("cbOnKeyable", "keyableOnCb", "notes", "matrices", "multis"):
        mine = converted.node(name)._record.attributes()
        theirs = maya.node(name)._record.attributes()
        assert [(r.type, r.name, r.flags) for r in mine] == [
            (r.type, r.name, r.flags) for r in theirs
        ]


def _compare_with_maya(
    path: Path, scene: Scene | None = None
) -> tuple[int, list[object]]:
    """Values and flags of `scene`, `path` parsed by default, against Maya's
    JSON for `path`."""
    if scene is None:
        scene = py_maya_scene.parse(path)
    truth = json.loads(path.with_name(path.name + ".json").read_text(encoding="ascii"))
    nodes = {n.path if not n.is_default else n.name: n for n in scene.nodes}
    compared = 0
    wrong: list[object] = []
    for node_path, attributes in truth["values"].items():
        node = nodes[node_path]
        for name, maya_value, maya_flags in attributes:
            attribute = node.attr(name)
            if attribute._is_connected():
                continue
            flags = [attribute.locked, attribute.keyable, attribute.channel_box]
            if flags != maya_flags:
                wrong.append((node_path, attribute, flags, maya_flags))
            try:
                value = attribute.value
            except NotImplementedError:
                continue
            if isinstance(value, Xform):  # `getAttr` composes the matrix
                continue
            compared += 1
            if not _same(value, maya_value):
                wrong.append((node_path, attribute, value, maya_value))
    return compared, wrong


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_values_in_scene_units(path: Path) -> None:
    # The scene is in metres, degrees and ntsc, .mb stores centimetres,
    # radians and ticks
    scene = py_maya_scene.parse(path)
    assert _value(scene, "values.t") == pytest.approx((1, 2, 3))
    assert _value(scene, "values.translateY") == pytest.approx(2)
    assert _value(scene, "values.r") == pytest.approx((10, 20, 30))
    assert _value(scene, "values.ro") == 2
    assert _value(scene, "values.it") is False
    assert _value(scene, "added.dst") == pytest.approx(0.5)
    assert _value(scene, "added.ang") == pytest.approx(45)
    assert _value(scene, "added.pos") == pytest.approx((1, 2, 3))
    assert _value(scene, "added.cls") == (4, -5)
    assert _value(scene, "time1.o") == pytest.approx(7.5)
    assert _value(scene, "defaultResolution.w") == 1280
    assert _value(scene, "sequence.fe") == 12
    # Keys in frames and metres
    keys = _value(scene, "anim_translateX.ktv")
    assert keys == [pytest.approx((1, 1)), pytest.approx((30, 2))]
    assert _value(scene, "anim_translateX.ktv[1].kt") == pytest.approx(30)


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_compound_children_and_ranges(path: Path) -> None:
    scene = py_maya_scene.parse(path)
    # .mb stores the colour's children apart, .ma the parent
    assert _value(scene, "color.ovrgb") == (1.0, 0.5, 0.0)
    assert _value(scene, "color.ovcg") == 0.5
    # .ma splits this range every 250 elements
    shape = scene.node("rangeShape")
    assert shape.attr("pt[299]").value == pytest.approx((0, 2.99, 0))
    # pt[0] keeps its default, so neither format stores it
    assert len(shape.attr("pt").value) == 299
    # A sparse multi lists its stored elements
    assert _value(scene, "added.spr") == [1.0, 2.0]
    assert _value(scene, "added.spr[3]") == 0.0


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_listing(path: Path) -> None:
    scene = py_maya_scene.parse(path)

    def names(node: str) -> list[str]:
        return [a.name for a in scene.node(node).attributes]

    # .mb stores the colour's children apart, .ma the parent
    assert names("color") == ["ove", "ovrgbf", "ovrgb"]
    assert names("locks") == ["v", "t", "r", "ro"]
    # Elements and ranges come as their multi
    assert names("added")[-1] == "spr"
    assert names("rangeShape").count("pt") == 1
    assert "uvst[0].uvsp" in names("rangeShape")
    assert "ktv" in names("anim_translateX")


def test_strings_without_spec(tmp_path: Path) -> None:
    path = tmp_path / "plugin.ma"
    path.write_bytes(
        b'createNode pluginCache -n "cache";\n'
        b'\tsetAttr ".cfp" -type "string" "P:/cache/a.abc";\n'
    )
    scene = py_maya_scene.parse(path)
    attribute = scene.node("cache").attr("cfp")
    assert attribute.spec is None
    assert attribute.value == "P:/cache/a.abc"
    attribute.value = "P:/cache/b.abc"
    with pytest.raises(TypeError):
        attribute.value = 2
    with pytest.raises(NotImplementedError):
        scene.node("cache").attr("other").value = "P:/cache/c.abc"
    scene.save_as(tmp_path / "saved.ma")
    saved = py_maya_scene.parse(tmp_path / "saved.ma")
    assert saved.node("cache").attr("cfp").value == "P:/cache/b.abc"


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_data_values(path: Path) -> None:
    scene = py_maya_scene.parse(path)
    # Matrices are never converted to the scene's units
    matrix = [1.0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 2, 3, 1]
    assert _value(scene, "added.dmx") == matrix
    assert _value(scene, "added.amx") == matrix
    assert _value(scene, "added.dbs") == [1.5, 2.5]
    assert _value(scene, "added.ins") == [1, -2, 3]
    assert _value(scene, "added.pts") == [(1, 2, 3, 1), (4, 5, 6, 1)]
    assert _value(scene, "added.vcs") == [(1, 2, 3), (4, 5, 6)]
    xform = _value(scene, "posedPose.xm[0]")
    assert isinstance(xform, Xform)
    assert xform.translate == pytest.approx((100, 200, 300))
    assert xform.rotate_pivot == pytest.approx((100, 100, 100))
    # An unset matrix reads as its default
    assert _value(scene, "values.opm") == [
        1.0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        1,
    ]


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_flags(path: Path) -> None:
    scene = py_maya_scene.parse(path)
    locks = scene.node("locks")
    assert locks.attr("t").locked
    # Locked through its parent
    assert locks.attr("tx").locked
    assert locks.attr("rx").locked and not locks.attr("ry").locked
    assert not locks.attr("rz").keyable and locks.attr("rz").channel_box
    assert locks.attr("ro").keyable
    assert not locks.attr("v").keyable
    assert scene.node("values").attr("tx").keyable


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_values_not_known(path: Path) -> None:
    scene = py_maya_scene.parse(path)
    with pytest.raises(NotImplementedError):
        _value(scene, "values.wm")  # computed by Maya
    with pytest.raises(NotImplementedError):
        _value(scene, "rangeShape.vt[0]")  # mesh data
    with pytest.raises(NotImplementedError):
        _value(scene, "anim_translateX.kit[0]")  # kept by the node


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_set_values(path: Path, tmp_path: Path) -> None:
    scene = py_maya_scene.parse(path)
    scene.node("values").attr("tx").value = 4
    scene.node("values").attr("r").value = (15, 25, 35)
    scene.node("added").attr("dst").value = 2
    scene.node("color").attr("ovcg").value = 0.25
    scene.node("rangeShape").attr("pt[5]").value = (0, 1, 0)
    scene.node("time1").attr("o").value = 10
    scene.node("values").attr("it").value = True
    scene.node("values").attr("ovc").value = 31
    target = tmp_path / path.name
    scene.save_as(target)
    saved = py_maya_scene.parse(target)
    assert _value(saved, "values.t") == pytest.approx((4, 2, 3))
    assert _value(saved, "values.r") == pytest.approx((15, 25, 35))
    assert _value(saved, "added.dst") == pytest.approx(2)
    assert _value(saved, "color.ovrgb") == (1.0, 0.25, 0.0)
    assert _value(saved, "rangeShape.pt[5]") == pytest.approx((0, 1, 0))
    assert _value(saved, "rangeShape.pt[6]") == pytest.approx((0, 0.06, 0))
    assert _value(saved, "time1.o") == pytest.approx(10)
    assert _value(saved, "values.it") is True
    assert _value(saved, "values.ovc") == 31


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_set_values_refused(path: Path) -> None:
    scene = py_maya_scene.parse(path)
    with pytest.raises(ValueError, match="locked"):
        scene.node("locks").attr("tx").value = 1
    with pytest.raises(ValueError, match="connected"):
        scene.node("anim").attr("tx").value = 1
    with pytest.raises(NotImplementedError):
        scene.node("anim_translateX").attr("kit[0]").value = 1  # kept by the node


def test_creation_flags() -> None:
    """A new shape's `v` is not keyable, so a `.ma` that leaves `-k` out
    reads not keyable in Maya, and a keyable one needs `-k on`."""
    scene = py_maya_scene.parse(SAMPLES / "maya2025" / "units.mb")
    shape = scene.node("rangeShape").attr("v")
    assert shape.spec is not None and not shape.spec.keyable
    shape.keyable = True
    converted = scene._convert("out.ma")
    assert converted.node("rangeShape").attr("v").keyable
    assert b'setAttr -k on ".v"' in converted._storage.to_bytes()


def test_attributes_newer_than_the_file() -> None:
    """`objectSet.cscol` came after Maya 2022, which refuses a `.ma` setting
    it: a 2022 file has no spec for it, so nothing writes it."""
    old = py_maya_scene.parse(SAMPLES / "maya2022" / "units.ma")
    new = py_maya_scene.parse(SAMPLES / "maya2025" / "units.ma")
    assert new.node("initialShadingGroup").attr("cscol").spec is not None
    cscol = old.node("initialShadingGroup").attr("cscol")
    assert cscol.spec is None
    with pytest.raises(TypeError):
        cscol.value = (1.0, 0.0, 0.0)
    with pytest.raises(NotImplementedError):
        cscol.channel_box = True


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_set_plain_compound(path: Path, tmp_path: Path) -> None:
    """A compound that is not a multi element gets a record per child, as
    Maya writes it: Maya ignores a record of the whole compound."""
    scene = py_maya_scene.parse(path)
    scene.node("values").attr("xtle").value = (True, False, True)
    target = tmp_path / path.name
    scene.save_as(target)
    saved = py_maya_scene.parse(target).node("values")
    assert saved.attr("xtle").value == (True, False, True)
    names = [r.name for r in saved._record.attributes()]
    assert "xtle" not in names and {"xtxe", "xtze"} <= set(names)


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_set_values_checked(path: Path) -> None:
    """Values and plugs Maya refuses are refused before anything is written."""
    scene = py_maya_scene.parse(path)
    before = scene._storage.to_bytes()
    refused = [
        ("added.spr", 1.0, ValueError),  # a whole multi
        ("anim_translateX.kv", 1.0, ValueError),  # in a multi, no element index
        ("rangeShape.pt[4:5]", (0, 1, 0), NotImplementedError),
        ("values.tx", "1.5", TypeError),
        ("values.tx", None, TypeError),
        ("values.tx", math.nan, ValueError),
        ("values.tx", -math.inf, ValueError),
        ("values.ro", 2**15, ValueError),  # enum
        ("values.ro", 6, ValueError),  # no such field
        ("values.ovc", 32, ValueError),  # beyond its maximum, 31
        ("defaultResolution.w", 2**31, ValueError),  # long
        ("time1.o", 1e300, ValueError),
        ("color.ovcg", 1e39, ValueError),  # float
        ("values.r", (15, "x", 35), TypeError),
        ("values.r", (15, 25), ValueError),
    ]
    for plug, value, error in refused:
        with pytest.raises(error):
            _set(scene, plug, value)
    for flag in ("locked", "keyable", "channel_box"):
        with pytest.raises(TypeError):
            setattr(scene.node("values").attr("tx"), flag, "no")
        with pytest.raises(TypeError):
            setattr(scene.node("values").attr("tx"), flag, None)
    with pytest.raises(ValueError):
        scene.node("anim_translateX").attr("kv").locked = True
    with pytest.raises(NotImplementedError):
        scene.node("rangeShape").attr("cp[1]").channel_box = True  # kept by the node
    assert scene._storage.to_bytes() == before


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_write_back(path: Path) -> None:
    """Writing back the value read changes nothing, also in a scene in metres
    where `.mb` stores centimetres."""
    scene = py_maya_scene.parse(path)
    before = scene._storage.to_bytes()
    count = 0
    for node in scene.nodes:
        for attribute in node.attributes:
            if not attribute._is_numeric() or attribute._is_array():
                continue
            if attribute.locked or attribute._is_connected():
                continue
            try:
                value = attribute.value
            except NotImplementedError:
                continue
            attribute.value = value
            attribute.locked = attribute.locked
            attribute.keyable = attribute.keyable
            attribute.channel_box = attribute.channel_box
            count += 1
    assert count > 50
    assert scene._storage.to_bytes() == before


@pytest.mark.parametrize("version", ["maya2018", "maya2022", "maya2025"])
def test_write_back_long_string(version: str) -> None:
    # Maya writes a long string as `("..." + "...")`
    scene = py_maya_scene.parse(
        SAMPLES / version / "longstrings.ma", load_references=False
    )
    before = scene._storage.to_bytes()
    note = scene.node("noteHolder").attr("longNote")
    note.value = note.value
    assert scene._storage.to_bytes() == before


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_add_records(path: Path, tmp_path: Path) -> None:
    """Plugs the file does not store get a record of their own."""
    scene = py_maya_scene.parse(path)
    values = scene.node("values")
    values.attr("shxy").value = 0.5
    scene.node("added").attr("spr[3]").value = 4
    values.attr("tz").locked = True  # `.t` has a record, `tz` none
    scene.node("rangeShape").attr("pt[5]").locked = True  # in a range record
    scene.node("sequence").attr("fileTextureName").value = "P:/new.exr"
    target = tmp_path / path.name
    scene.save_as(target)
    saved = py_maya_scene.parse(target)
    assert _value(saved, "values.sh") == pytest.approx((0.5, 0, 0))
    assert _value(saved, "added.spr") == [1.0, 4.0, 2.0]
    assert saved.node("values").attr("tz").locked
    assert not saved.node("values").attr("tx").locked
    assert saved.node("rangeShape").attr("pt[5]").locked
    assert not saved.node("rangeShape").attr("pt[6]").locked
    assert "P:/new.exr" in {d.path for d in saved.dependencies()}


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_set_flags(path: Path, tmp_path: Path) -> None:
    scene = py_maya_scene.parse(path)
    values = scene.node("values")
    values.attr("t").locked = True
    values.attr("ro").keyable = True
    scene.node("locks").attr("rx").locked = False
    # Keyable and channel box are exclusive, as in Maya
    values.attr("tx").channel_box = True
    scene.node("locks").attr("rz").keyable = True
    # A keyable string: `.mb` needs a flags record to turn it off
    scene.node("rangeShape").attr("uvst[0].uvsn").keyable = False
    target = tmp_path / path.name
    scene.save_as(target)
    saved = py_maya_scene.parse(target)
    assert saved.node("values").attr("ty").locked
    assert saved.node("values").attr("ro").keyable
    assert not saved.node("locks").attr("rx").locked
    tx = saved.node("values").attr("tx")
    assert (tx.keyable, tx.channel_box) == (False, True)
    rz = saved.node("locks").attr("rz")
    assert (rz.keyable, rz.channel_box) == (True, False)
    assert not saved.node("rangeShape").attr("uvst[0].uvsn").keyable
    with pytest.raises(NotImplementedError):
        saved.node("rangeShape").attr("pt[4:5]").locked = True


@pytest.mark.parametrize("path", UNITS, ids=_id)
def test_lock_stays_off_size_records(path: Path, tmp_path: Path) -> None:
    """Maya writes a locked multi's lock in a flags record of its own, never
    on the size record."""
    scene = py_maya_scene.parse(path)
    scene.node("lightLinker1").attr("slnk").locked = True
    target = tmp_path / path.name
    scene.save_as(target)
    saved = py_maya_scene.parse(target)
    assert saved.node("lightLinker1").attr("slnk").locked
    mb = saved if path.suffix == ".mb" else saved._convert("out.mb")
    for record in mb.node("lightLinker1")._record.attributes():
        _, flags, raw = split_attribute(record._chunk.data)
        if flags & SIZE_FLAG and len(raw) == 4:
            assert not flags & LOCKED_BIT, record.name


def test_range_records_hold_the_multis_flags(tmp_path: Path) -> None:
    """A range record's flags, lock included, are the multi's, not its
    elements' (measured on Maya 2025)."""
    path = tmp_path / "ranges.ma"
    path.write_bytes(
        b'createNode transform -n "g";\n'
        b'\taddAttr -ci true -m -sn "zz" -ln "zz" -at "double";\n'
        b'\tsetAttr -s 2 ".zz[0:1]"  1 2;\n'
        b'\tsetAttr -l on -cb on ".zz[0:1]";\n'
    )
    node = py_maya_scene.parse(path).node("g")
    assert (node.attr("zz").locked, node.attr("zz").channel_box) == (True, True)
    for name in ("zz[0]", "zz[1]"):
        element = node.attr(name)
        assert (element.locked, element.keyable, element.channel_box) == (
            False,
            False,
            False,
        )


def test_float_beyond_its_range_reads_infinite(tmp_path: Path) -> None:
    path = tmp_path / "huge.ma"
    path.write_bytes(b'createNode lambert -n "m";\n\tsetAttr ".dc" -1e300;\n')
    assert py_maya_scene.parse(path).node("m").attr("dc").value == -math.inf


@pytest.mark.parametrize("ext", ["mb", "ma"])
def test_clear_bit_on_data_record(ext: str) -> None:
    # Maya 2022 reports `aiImage.cs` keyable, its `.mb` record has the bit clear
    scene = py_maya_scene.parse(SAMPLES / "maya2024" / f"deps.{ext}")
    assert scene.node("aiImage1").attr("cs").keyable


@pytest.mark.parametrize("words", ['-typ "double3" ".t"', '".t" -typ "double3"'])
def test_short_type_flag(tmp_path: Path, words: str) -> None:
    path = tmp_path / "typed.ma"
    path.write_bytes(
        f'createNode transform -n "n";\n\tsetAttr {words} 1 2 3;\n'.encode()
    )
    assert py_maya_scene.parse(path).node("n").attr("t").value == (1.0, 2.0, 3.0)
