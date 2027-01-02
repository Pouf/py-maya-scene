"""Commands that make a shape with its transform, `curve`, `circle` and the
primitives, measured in Maya 2022 and 2025."""

from __future__ import annotations

import logging
from functools import partial
from typing import TYPE_CHECKING, Any, Callable

from ..binary import geometry as geo
from ..resolvers.file_attributes import maya_year
from . import primitives, round_primitives
from .component_sets import connect
from .edits import (
    MEL_WORDS,
    asked_name,
    connect_attr,
    default_name,
    legal_name,
    named,
    next_name,
    resolved_name,
    set_attr,
)
from .flags import COMMAND_ERROR, check_flags, strings
from .geometry import keep_colours, keep_tags, keep_uvs
from .names import in_namespace
from .node_edits import _free_name, create_named
from .set_edits import _member_plug

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names


log = logging.getLogger(__name__)

_CURVE_FLAGS = ("degree", "point", "knot", "name", "periodic")


_NO_SPAN = "Need at least (degree + 1) control vertices to create a curve span"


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
    if flags.get("periodic") and flags.get("knot") is None:
        log.warning('Ignoring "-per".  Must specify knots with the "-per" option.')
        if flags.get("point"):
            raise RuntimeError(COMMAND_ERROR)
        raise RuntimeError(_NO_SPAN)
    if flags.get("periodic") or strings(args):
        raise NotImplementedError("curve that is periodic or edits a curve")
    degree = int(flags.get("degree", 3))
    if degree < 1:
        log.warning("Curve/Surface degree cannot be less than 1 (using 1)")
        degree = 1
    given = [tuple(float(n) for n in p) for p in flags.get("point") or []]
    count = len(given)
    if not count:
        raise RuntimeError(_NO_SPAN)
    if count <= degree:
        # Maya makes a curve of no span
        raise NotImplementedError(f"curve of {count} points and degree {degree}")
    if flags.get("knot") is not None:
        knots = [float(k) for k in flags["knot"]]
        if len(knots) != count + degree - 1:
            size = "short" if len(knots) < count + degree - 1 else "long"
            raise RuntimeError(
                f"Knot vector is too {size}.  Must have length (#CVs + degree - 1)"
            )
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
    shape_name = default_name(names, "curveShape")
    holder_name = named(names, flags, "curve", partial(resolved_name, dag=True))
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
    "subdivisionsWidth": "subdivisionsWidth",
    "subdivisionsHeight": "subdivisionsHeight",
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
        int(flags.get("subdivisionsWidth", flags.get("subdivisionsX", 10))),
        int(flags.get("subdivisionsHeight", flags.get("subdivisionsY", 10))),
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
    "subdivisionsWidth": "subdivisionsWidth",
    "subdivisionsHeight": "subdivisionsHeight",
    "subdivisionsDepth": "subdivisionsDepth",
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


# `polyCylinder` and `polyCone` flags and the plugs of the creator node they set
_ROUND_VALUES = {
    "radius": "radius",
    "height": "height",
    "subdivisionsX": "subdivisionsAxis",
    "subdivisionsY": "subdivisionsHeight",
    "subdivisionsZ": "subdivisionsCaps",
    "subdivisionsAxis": "subdivisionsAxis",
    "subdivisionsHeight": "subdivisionsHeight",
    "subdivisionsCaps": "subdivisionsCaps",
    "axis": "axis",
    "createUVs": "createUVs",
    "roundCap": "roundCap",
}


_VALUES = {
    # Maya names the caps of a cone another way
    "polyCone": {
        **_ROUND_VALUES,
        "subdivisionsZ": "subdivisionsCap",
        "subdivisionsCaps": "subdivisionsCap",
    },
    "polyCylinder": _ROUND_VALUES,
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
            int(flags.get("subdivisionsWidth", flags.get("subdivisionsX", 1))),
            int(flags.get("subdivisionsHeight", flags.get("subdivisionsY", 1))),
            int(flags.get("subdivisionsDepth", flags.get("subdivisionsZ", 1))),
        ),
        _axis(flags),
        int(flags.get("createUVs", 3)),
    )
    return _primitive(names, wiring, flags, "polyCube", "pCube", mesh, tags)


def dress_mesh(
    wiring: Wiring,
    shape: Node,
    mesh: geo.Mesh | None,
    tags: list[primitives.Tag],
    colour: str | None = None,
) -> None:
    """Give a new mesh shape the attributes Maya gives it, with its mesh, its
    component tags and the name of its current colour set when no history
    makes them."""
    name = wiring.names.name(shape)
    text = {"type": "string"}
    set_attr(wiring, (f"{name}.visibility",), {"keyable": False})
    set_attr(wiring, (f"{name}.visibleInReflections", True), {})
    set_attr(wiring, (f"{name}.visibleInRefractions", True), {})
    uv_sets = ["map1"]
    if mesh is not None:
        keep_tags(shape, tags)
        uv_sets = [kept[0] for kept in mesh.uv_sets]
    if len(uv_sets) > 1:
        shape.scene._add_size(shape, "uvst", len(uv_sets))
    for index, uv_set in enumerate(uv_sets):
        set_attr(wiring, (f"{name}.uvSet[{index}].uvSetName", uv_set), text)
        if mesh is not None:
            keep_uvs(shape, mesh, index, index)
    if uv_sets:
        current = uv_sets[mesh.current_uv if mesh is not None else 0]
        set_attr(wiring, (f"{name}.currentUVSet", current), text)
    set_attr(wiring, (f"{name}.displayColorChannel", "Diffuse"), text)
    colour_sets = mesh.colour_sets if mesh is not None else []
    if colour is not None:
        set_attr(wiring, (f"{name}.currentColorSet", colour), text)
    if len(colour_sets) > 1:
        shape.scene._add_size(shape, "clst", len(colour_sets))
    for index, kept in enumerate(colour_sets):
        plug = f"{name}.colorSet[{index}]"
        set_attr(wiring, (f"{plug}.colorName", kept[0]), text)
        if kept[1] != 4:
            set_attr(wiring, (f"{plug}.representation", kept[1]), {})
        keep_colours(shape, kept, index)
    for multiplier in (
        "collisionOffsetVelocityMultiplier",
        "collisionDepthVelocityMultiplier",
    ):
        set_attr(wiring, (f"{name}.{multiplier}[0]", 0.0, 1.0, 1), {})
    if mesh is not None:
        uv, colour_places = range(len(uv_sets)), range(len(colour_sets))
        shape.scene._add_mesh(shape, mesh, list(uv), list(colour_places))
    # Maya writes a normal type below the limits `setAttr` keeps
    shape.attr("normalType")._write(0)


def shade(wiring: Wiring, shape: Node) -> None:
    """Put a shape in the shading group Maya starts with."""
    target = "initialShadingGroup.dagSetMembers"
    connect(wiring, _member_plug(wiring, shape), target, True)


def _poly_round(
    command: str,
    default: str,
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A cylinder or cone mesh as `polyCylinder` and `polyCone` make it, as
    `polyPlane` makes a plane."""
    check_flags(command, flags, ("name", "constructionHistory", *_ROUND_VALUES))
    linear = names.scene.units.size("linear")
    counts = []
    for flag, short, count in (("Axis", "X", 20), ("Height", "Y", 1), ("Caps", "Z", 0)):
        given = flags.get(f"subdivisions{flag}", flags.get(f"subdivisions{short}"))
        counts.append(count if given is None else int(given))
    mesh, tags = round_primitives.SHAPES[command](
        _size(flags, "radius", linear),
        float(flags["height"]) * linear if flags.get("height") is not None else 2.0,
        (counts[0], counts[1], counts[2]),
        bool(flags.get("roundCap")),
        int(flags.get("createUVs", 2)),
        _axis(flags),
        maya_year(names.scene.version),
    )
    return _primitive(names, wiring, flags, command, default, mesh, tags)


poly_cylinder = partial(_poly_round, "polyCylinder", "pCylinder")
poly_cone = partial(_poly_round, "polyCone", "pCone")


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
        creator = create_named(names, wiring, kind, default_name(names, kind))
    holder, shape = _transform_and_shape(names, wiring, flags, default, "mesh")
    name = names.name(shape)
    dress_mesh(wiring(), shape, None if history else mesh, tags)
    shade(wiring(), shape)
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
    kinds = ("makeNurbCircle", "nurbsCircle")
    return _nurbs(names, wiring, flags, kinds, _CIRCLE_VALUES, curve)


# `nurbsPlane` and `cylinder` flags and the plugs of the creator node they set
_NURBS_PLANE_VALUES = {
    "width": "width",
    "lengthRatio": "lengthRatio",
    "axis": "axis",
    "pivot": "pivot",
    "degree": "degree",
    "patchesU": "patchesU",
    "patchesV": "patchesV",
}
_CYLINDER_VALUES = {
    "radius": "radius",
    "heightRatio": "heightRatio",
    "axis": "axis",
    "pivot": "pivot",
    "degree": "degree",
    "sections": "sections",
    "spans": "spans",
}


def nurbs_plane(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A flat surface as `nurbsPlane` makes it, made by a `makeNurbPlane`
    node with `constructionHistory`, Maya's default, stored without."""
    known = ("name", "constructionHistory", *_NURBS_PLANE_VALUES)
    check_flags("nurbsPlane", flags, known)
    width = _size(flags, "width", names.scene.units.size("linear"))
    surface = primitives.surface_plane(
        width,
        width * float(flags.get("lengthRatio", 1.0)),
        (int(flags.get("patchesU", 1)), int(flags.get("patchesV", 1))),
        _degree(flags, (1, 2, 3, 5, 7)),
        tuple(float(v) for v in flags.get("axis", (1.0, 0.0, 0.0))),
        _pivot(names, flags),
    )
    values = _NURBS_PLANE_VALUES
    return _nurbs(
        names, wiring, flags, ("makeNurbPlane", "nurbsPlane"), values, surface
    )


def cylinder(
    names: Names, wiring: Callable[[], Wiring], flags: dict[str, Any]
) -> tuple[Node, list[str]]:
    """A tube of a surface as `cylinder` makes it, made by a
    `makeNurbCylinder` node with `constructionHistory`, Maya's default,
    stored without."""
    known = ("name", "constructionHistory", *_CYLINDER_VALUES)
    check_flags("cylinder", flags, known)
    surface = primitives.surface_cylinder(
        _size(flags, "radius", names.scene.units.size("linear")),
        float(flags.get("heightRatio", 2.0)),
        (int(flags.get("sections", 8)), int(flags.get("spans", 1))),
        _degree(flags, (1, 3)),
        tuple(float(v) for v in flags.get("axis", (1.0, 0.0, 0.0))),
        _pivot(names, flags),
    )
    values = _CYLINDER_VALUES
    return _nurbs(
        names, wiring, flags, ("makeNurbCylinder", "nurbsCylinder"), values, surface
    )


def _degree(flags: dict[str, Any], known: tuple[int, ...]) -> int:
    degree = int(flags.get("degree", 3))
    if degree not in known:
        raise NotImplementedError(f"a surface of degree {degree}")
    return degree


def _pivot(names: Names, flags: dict[str, Any]) -> tuple[float, float, float]:
    linear = names.scene.units.size("linear")
    x, y, z = (float(v) * linear for v in flags.get("pivot", (0.0, 0.0, 0.0)))
    return x, y, z


# What Maya sets on the shape of a new surface
_SURFACE_VALUES: tuple[tuple[Any, ...], ...] = (
    ("visibleInReflections", True),
    ("visibleInRefractions", True),
    ("collisionOffsetVelocityMultiplier[0]", 0.0, 1.0, 1),
    ("collisionDepthVelocityMultiplier[0]", 0.0, 1.0, 1),
    ("divisionsU", 0),
    ("divisionsV", 0),
    ("curvePrecision", 4),
    ("curvePrecisionShaded", 1),
)


def dress_nurbs(wiring: Wiring, shape: Node) -> None:
    """Set what Maya does on the shape of a new curve or surface."""
    name = wiring.names.name(shape)
    set_attr(wiring, (f"{name}.visibility",), {"keyable": False})
    if shape.type == "nurbsSurface":
        for plug, *values in _SURFACE_VALUES:
            set_attr(wiring, (f"{name}.{plug}", *values), {})


def _nurbs(
    names: Names,
    wiring: Callable[[], Wiring],
    flags: dict[str, Any],
    kinds: tuple[str, str],
    values: dict[str, str],
    geometry: geo.NurbsCurve | geo.NurbsSurface,
) -> tuple[Node, list[str]]:
    """The transform and the curve or surface shape a primitive command makes,
    `kinds` its creator node and the base name of its transform. Returns the
    transform to select and what Maya returns."""
    kind, default = kinds
    shape_type, output = "nurbsSurface", "outputSurface"
    if isinstance(geometry, geo.NurbsCurve):
        shape_type, output = "nurbsCurve", "outputCurve"
    creator = None
    if flags.get("constructionHistory", True):
        _check_name(flags)
        # Maya makes the creator node first
        creator = create_named(names, wiring, kind, default_name(names, kind))
    holder, shape = _transform_and_shape(names, wiring, flags, default, shape_type)
    dress_nurbs(wiring(), shape)
    made = [names.name(holder)]
    if creator is None:
        names.scene._set_geometry(shape, geometry)
    else:
        name, creator_name = names.name(shape), names.name(creator)
        set_attr(wiring(), (f"{name}.tweak", True), {})
        _set_given(wiring(), creator_name, flags, values)
        plugs = (f"{creator_name}.{output}", f"{name}.create")
        connect_attr(names.scene, wiring(), plugs, {})
        made.append(creator_name)
    if shape_type == "nurbsSurface":
        shade(wiring(), shape)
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
        given = str(flags["name"])
        base = asked_name(names, given)
        transform = _free_name(scene, base, True, None)
        # It goes whole before `Shape`, with the number it got when it is in
        # no namespace and holds no character Maya changes
        kept = ":" in transform or given.rpartition(":")[2] not in base
        shape_name = f"{base if kept else transform}Shape"
    else:
        transform = next_name(scene, in_namespace(names, default))
        stem = transform.rstrip("0123456789")
        shape_name = f"{stem}Shape{transform[len(stem) :]}"
    holder = create_named(names, wiring, "transform", transform)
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
