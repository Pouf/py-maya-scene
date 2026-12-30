"""Commands that make a shape with its transform, `curve`, `circle` and the
primitives, measured in Maya 2022 and 2025."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from ..binary import geometry as geo
from . import primitives
from .component_sets import connect
from .edits import (
    MEL_WORDS,
    asked_name,
    connect_attr,
    legal_name,
    named,
    next_name,
    set_attr,
)
from .flags import check_flags, strings
from .geometry import keep_tags, keep_uvs
from .names import in_namespace
from .node_edits import _free_name, create_named
from .set_edits import _member_plug

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names


_CURVE_FLAGS = ("degree", "point", "knot", "name", "periodic")


def curve(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Node:
    """A NURBS curve through the points given, its knots clamped unless
    given, under a transform named `name` or `curve1`, its shape the next
    `curveShape`."""
    check_flags("curve", flags, _CURVE_FLAGS)
    if flags.get("periodic") or strings(args):
        raise NotImplementedError("curve that is periodic or edits a curve")
    degree = int(flags.get("degree", 3))
    given = [tuple(float(n) for n in p) for p in flags.get("point") or []]
    count = len(given)
    if count <= degree:
        raise RuntimeError("Not enough points for the degree.")
    if flags.get("knot") is not None:
        knots = [float(k) for k in flags["knot"]]
        if len(knots) != count + degree - 1:
            raise RuntimeError("Wrong number of knots.")
    else:
        spans = count - degree
        knots = (
            [0.0] * degree
            + [float(k) for k in range(1, spans)]
            + [float(spans)] * degree
        )
    scene = names.scene
    linear = scene.units.size("linear")
    numbers = []
    for position in given:
        numbers += [number * linear for number in position[:3]]
    shape_name = next_name(scene, "curveShape")
    holder_name = named(names, flags, "curve")
    holder = create_named(names, wiring, "transform", holder_name)
    shape = create_named(names, wiring, "nurbsCurve", shape_name, names.name(holder))
    value = geo.NurbsCurve(degree, count - degree, 0, False, 3, knots, numbers)
    scene._set_geometry(shape, value)
    return holder


# `polyPlane` flags and the plugs of the creator node they set
_PLANE_VALUES = {
    "width": "width",
    "height": "height",
    "subdivisionsX": "subdivisionsWidth",
    "subdivisionsY": "subdivisionsHeight",
    "axis": "axis",
    "createUVs": "createUVs",
}


def _size(flags: dict[str, Any], name: str, linear: float) -> float:
    """A size flag in centimetres. Maya makes a size that is not given a
    centimetre, whatever the scene's unit."""
    if flags.get(name) is None:
        return 1.0
    return float(flags[name]) * linear


def poly_plane(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A plane mesh as `polyPlane` makes it, made by a `polyPlane` node with
    `constructionHistory`, Maya's default, stored in the mesh without, in
    the initial shading group. Returns the transform to select and what
    Maya returns."""
    check_flags("polyPlane", flags, ("name", "constructionHistory", *_PLANE_VALUES))
    linear = names.scene.units.size("linear")
    mesh, tags = primitives.plane(
        _size(flags, "width", linear),
        _size(flags, "height", linear),
        int(flags.get("subdivisionsX", 10)),
        int(flags.get("subdivisionsY", 10)),
        _axis(flags),
        int(flags.get("createUVs", 1)),
    )
    return _primitive(names, wiring, flags, "polyPlane", "pPlane", mesh, tags)


# `polyCube` flags and the plugs of the creator node they set
_CUBE_VALUES = {
    "width": "width",
    "height": "height",
    "depth": "depth",
    "subdivisionsX": "subdivisionsWidth",
    "subdivisionsY": "subdivisionsHeight",
    "subdivisionsZ": "subdivisionsDepth",
    "axis": "axis",
    "createUVs": "createUVs",
}


# `polySphere` flags and the plugs of the creator node they set
_SPHERE_VALUES = {
    "radius": "radius",
    "subdivisionsX": "subdivisionsAxis",
    "subdivisionsY": "subdivisionsHeight",
    "subdivisionsAxis": "subdivisionsAxis",
    "subdivisionsHeight": "subdivisionsHeight",
    "axis": "axis",
    "createUVs": "createUVs",
}


_VALUES = {
    "polyPlane": _PLANE_VALUES,
    "polyCube": _CUBE_VALUES,
    "polySphere": _SPHERE_VALUES,
}


def _axis(flags: dict[str, Any]) -> tuple[float, float, float]:
    """The direction of a primitive, y with no `axis`."""
    x, y, z = (float(v) for v in flags.get("axis", (0.0, 1.0, 0.0)))
    return primitives.direction((x, y, z))


def poly_sphere(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A sphere mesh as `polySphere` makes it, as `polyPlane` makes a plane."""
    check_flags("polySphere", flags, ("name", "constructionHistory", *_SPHERE_VALUES))
    around = flags.get("subdivisionsAxis", flags.get("subdivisionsX", 20))
    high = flags.get("subdivisionsHeight", flags.get("subdivisionsY", 20))
    linear = names.scene.units.size("linear")
    mesh = primitives.sphere(
        _size(flags, "radius", linear),
        int(around),
        int(high),
        _axis(flags),
        int(flags.get("createUVs", 2)),
    )
    return _primitive(names, wiring, flags, "polySphere", "pSphere", mesh, [])


def poly_cube(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A cube mesh as `polyCube` makes it, as `polyPlane` makes a plane."""
    check_flags("polyCube", flags, ("name", "constructionHistory", *_CUBE_VALUES))
    linear = names.scene.units.size("linear")
    mesh, tags = primitives.cube(
        _size(flags, "width", linear),
        _size(flags, "height", linear),
        _size(flags, "depth", linear),
        (
            int(flags.get("subdivisionsX", 1)),
            int(flags.get("subdivisionsY", 1)),
            int(flags.get("subdivisionsZ", 1)),
        ),
        _axis(flags),
        int(flags.get("createUVs", 3)),
    )
    return _primitive(names, wiring, flags, "polyCube", "pCube", mesh, tags)


def _primitive(
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
    kind: str,
    default: str,
    mesh: geo.Mesh,
    tags: list[primitives.Tag],
) -> tuple[Node, list[str]]:
    """The transform and mesh shape a polygon primitive command makes, the
    creator node of `kind` with history. Returns the transform to select and
    what Maya returns."""
    scene = names.scene
    history = flags.get("constructionHistory", True)
    creator = None
    if history:
        _check_name(flags)
        # Maya makes the creator node first
        creator = create_named(names, wiring, kind, next_name(scene, kind))
    holder, shape = _transform_and_shape(names, wiring, flags, default, "mesh")
    name = names.name(shape)
    set_attr(wiring(), (f"{name}.visibility",), {"keyable": False})
    set_attr(wiring(), (f"{name}.visibleInReflections", True), {})
    set_attr(wiring(), (f"{name}.visibleInRefractions", True), {})
    if not history:
        keep_tags(shape, tags)
    set_attr(wiring(), (f"{name}.uvSet[0].uvSetName", "map1"), {"type": "string"})
    if not history:
        keep_uvs(shape, mesh)
    set_attr(wiring(), (f"{name}.currentUVSet", "map1"), {"type": "string"})
    set_attr(wiring(), (f"{name}.displayColorChannel", "Diffuse"), {"type": "string"})
    for multiplier in (
        "collisionOffsetVelocityMultiplier",
        "collisionDepthVelocityMultiplier",
    ):
        set_attr(wiring(), (f"{name}.{multiplier}[0]", 0.0, 1.0, 1), {})
    if not history:
        scene._add_mesh(shape, mesh, [0], [])
    # Maya writes a normal type below the limits `setAttr` keeps
    shape.attr("normalType")._write(0)
    target = "initialShadingGroup.dagSetMembers"
    connect(wiring(), _member_plug(wiring(), shape), target, True)
    made = [names.name(holder)]
    if creator is not None:
        creator_name = names.name(creator)
        _set_given(wiring(), creator_name, flags, _VALUES[kind])
        plugs = (f"{creator_name}.output", f"{name}.inMesh")
        connect_attr(scene, wiring(), plugs, {})
        made.append(creator_name)
    return holder, made


# `circle` flags and the plugs of the creator node they set
_CIRCLE_VALUES = {
    "radius": "radius",
    "normal": "normal",
    "normalX": "normalX",
    "normalY": "normalY",
    "normalZ": "normalZ",
    "center": "center",
    "centerX": "centerX",
    "centerY": "centerY",
    "centerZ": "centerZ",
    "sections": "sections",
    "degree": "degree",
}


def make_circle(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A circle curve as `circle` makes it, made by a `makeNurbCircle` node
    with `constructionHistory`, Maya's default, stored without. Returns the
    transform to select and what Maya returns."""
    check_flags("circle", flags, ("name", "constructionHistory", *_CIRCLE_VALUES))
    scene = names.scene
    linear = scene.units.size("linear")
    normal = [float(v) for v in flags.get("normal", (0, 0, 1))]
    center = [float(v) * linear for v in flags.get("center", (0, 0, 0))]
    for index, axis in enumerate("XYZ"):
        if flags.get(f"normal{axis}") is not None:
            normal[index] = float(flags[f"normal{axis}"])
        if flags.get(f"center{axis}") is not None:
            center[index] = float(flags[f"center{axis}"]) * linear
    curve = primitives.circle(
        _size(flags, "radius", linear),
        primitives.direction((normal[0], normal[1], normal[2])),
        (center[0], center[1], center[2]),
        int(flags.get("sections", 8)),
        int(flags.get("degree", 3)),
    )
    creator = None
    if flags.get("constructionHistory", True):
        _check_name(flags)
        # Maya makes the creator node first
        creator = create_named(
            names, wiring, "makeNurbCircle", next_name(scene, "makeNurbCircle")
        )
    holder, shape = _transform_and_shape(
        names, wiring, flags, "nurbsCircle", "nurbsCurve"
    )
    name = names.name(shape)
    set_attr(wiring(), (f"{name}.visibility",), {"keyable": False})
    made = [names.name(holder)]
    if not flags.get("constructionHistory", True):
        scene._set_geometry(shape, curve)
        return holder, made
    set_attr(wiring(), (f"{name}.tweak", True), {})
    assert creator is not None  # made above with history
    creator_name = names.name(creator)
    _set_given(wiring(), creator_name, flags, _CIRCLE_VALUES)
    connect_attr(scene, wiring(), (f"{creator_name}.outputCurve", f"{name}.create"), {})
    made.append(creator_name)
    return holder, made


def _check_name(flags: dict[str, Any]) -> None:
    """Refuse a name no node can have, before a node is made."""
    if flags.get("name"):
        legal_name(str(flags["name"]))


def _transform_and_shape(
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
    default: str,
    shape_type: str,
) -> tuple[Node, Node]:
    """A transform named after `name` or `default` with a number, and its
    shape named as Maya names it, `Shape` before the number."""
    scene = names.scene
    if flags.get("name") in MEL_WORDS:
        # Maya names the shape after the word
        raise NotImplementedError(f"the name {flags['name']}, a word of MEL")
    if flags.get("name"):
        # A name only a node under another parent has is kept
        base = asked_name(names, str(flags["name"]))
        transform = _free_name(scene, base, True, None)
    else:
        transform = next_name(scene, in_namespace(names, default))
    stem = transform.rstrip("0123456789")
    holder = create_named(names, wiring, "transform", transform)
    shape_name = f"{stem}Shape{transform[len(stem) :]}"
    if flags.get("name"):
        # A name given goes whole before `Shape`, with the number it got
        shape_name = f"{transform}Shape"
    return holder, create_named(
        names, wiring, shape_type, shape_name, names.name(holder)
    )


def _set_given(
    wiring: Wiring, node: str, flags: dict[str, Any], values: dict[str, str]
) -> None:
    """Set the plugs of a creator node the flags given name."""
    for flag, plug in values.items():
        if flags.get(flag) is None:
            continue
        value = flags[flag]
        given = tuple(value) if isinstance(value, (list, tuple)) else (value,)
        set_attr(wiring, (f"{node}.{plug}", *given), {})
