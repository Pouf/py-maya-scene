"""Soft modifications, non linear deformers, wires and tensions made on
shapes, with the handles and the nodes Maya makes. Measured in Maya 2022 and
2025 on `rig` and `points`."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, NamedTuple

from ..binary.scene_chunks import float32_or_infinity as single
from ..resolvers.file_attributes import maya_year
from .attributes import resolved, settable, three
from .boxes import named_corners
from .deformer_making import (
    NOTHING,
    check_made,
    check_name,
    check_tag,
    deform_shapes,
    deformer_name,
    holder_matrix,
    make_deformer,
    members_of,
    name_after_handle,
    span,
)
from .deformers import _elements
from .duplicate import duplicate
from .edits import _free_name, add_attr, connect_attr, named, set_attr, set_free
from .flags import check_flags, several, strings
from .names import in_namespace
from .node_edits import create_named
from .nodes import first_shape
from .rig import _value, deformer_named
from .transforms import maya_angles, rotation

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)


def _deformed_words(
    names: Names, wiring: Wiring, words: list[str], flags: dict[str, Any]
) -> list[tuple[Node, list[str]]]:
    """The shapes a new deformer takes, refused when there is none."""
    check_tag(names, flags, words)
    members = members_of(wiring, words)
    check_name(flags)
    if not members:
        raise RuntimeError(NOTHING)
    return members


def _handle(
    names: Names, wiring: Callable[[], Wiring], name: str, kind: str
) -> tuple[Node, Node]:
    """The transform and the shape of the handle of a deformer of a name."""
    above = in_namespace(names, name)
    transform = create_named(names, wiring, "transform", f"{above}Handle")
    shape = create_named(
        names, wiring, kind, f"{transform.name}Shape", names.name(transform)
    )
    return transform, shape


_SOFT_VALUES = (
    "envelope",
    "relative",
    "falloffRadius",
    "falloffMode",
    "falloffMasking",
    "falloffAroundSelection",
)


def soft_mod(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A soft modification of shapes or of some of their points, its handle
    at the middle of their box or at `falloffCenter`."""
    check_made(flags)
    check_flags("softMod", flags, ("name", "split", "falloffCenter", *_SOFT_VALUES))
    words = strings(args)
    members = _deformed_words(names, wiring(), words, flags)
    places = [holder_matrix(wiring(), shape) for shape, _ in members]
    linear = names.scene.units.size("linear")
    center = flags.get("falloffCenter")
    if center is None:
        middle, _ = span(named_corners(wiring(), words))
        middle = [value / linear for value in middle]
    else:
        middle = [float(value) for value in center]
    made: dict[str, Node] = {}

    def handle(node: Node) -> None:
        transform, shape = _handle(names, wiring, names.name(node), "softModHandle")
        made["transform"], made["shape"] = transform, shape
        transform_name, shape_name = names.name(transform), names.name(shape)
        set_attr(wiring(), (f"{transform_name}.rotatePivot", *middle), {})
        set_attr(wiring(), (f"{transform_name}.scalePivot", *middle), {})
        set_attr(wiring(), (f"{shape_name}.isHistoricallyInteresting", 0), {})
        set_attr(wiring(), (f"{shape_name}.origin", *middle), {})

    name = deformer_name(names, flags, "softMod")
    node = deform_shapes(names, wiring, "softMod", name, members, handle)
    name = names.name(node)
    for number, place in enumerate(places):
        node.attr(f"geomMatrix[{number}]")._store_data(place)
    # The falloff curve, from 1 at the center to 0
    for number, entry in enumerate(((0, 1, 2), (1, 0, 2))):
        set_attr(wiring(), (f"{name}.falloffCurve[{number}]", *entry), {})
    for flag in _SOFT_VALUES:
        if flags.get(flag) is not None:
            set_free(wiring(), node, flag, flags[flag], bounded=False)
    if center is not None:
        set_attr(wiring(), (f"{name}.falloffCenter", *middle), {})
    transform_name = names.name(made["transform"])
    for source, destination in (
        (f"{transform_name}.worldMatrix[0]", f"{name}.matrix"),
        (f"{names.name(made['shape'])}.softModTransforms[0]", f"{name}.softModXforms"),
    ):
        connect_attr(names.scene, wiring(), (source, destination), {})
    name_after_handle(names, node, made["transform"])
    return made["transform"], [name, transform_name]


class _Setting(NamedTuple):
    """An attribute a non linear deformer adds, with its limits."""

    short_name: str
    long_name: str
    default: float = 0.0
    least: float | None = None
    most: float | None = None
    soft_least: float | None = None
    soft_most: float | None = None
    kind: str = "double"


_BOUNDS = (
    _Setting("lb", "lowBound", -1, None, 0, -10, 0),
    _Setting("hb", "highBound", 1, 0, None, 0, 10),
)
_PI = 3.14159
_SETTINGS = {
    "bend": (
        _Setting("cur", "curvature", 0, None, None, -_PI, _PI, "doubleAngle"),
        *_BOUNDS,
    ),
    "flare": (
        _Setting("sfx", "startFlareX", 1, None, None, 0, 10),
        _Setting("sfz", "startFlareZ", 1, None, None, 0, 10),
        _Setting("efx", "endFlareX", 1, None, None, 0, 10),
        _Setting("efz", "endFlareZ", 1, None, None, 0, 10),
        _Setting("crv", "curve", 0, None, None, -3, 3),
        *_BOUNDS,
    ),
    "sine": (
        _Setting("amp", "amplitude", 0, None, None, -5, 5),
        _Setting("wav", "wavelength", 2, 0.001, None, 0.1, 10),
        _Setting("off", "offset", 0, None, None, -10, 10),
        _Setting("dr", "dropoff", 0, -1, 1),
        *_BOUNDS,
    ),
    "squash": (
        _Setting("fac", "factor", 0, None, None, -10, 10),
        _Setting("exp", "expand", 1, 0, None, 0, 10),
        _Setting("mp", "maxExpandPos", 0.5, 0.01, 0.99),
        _Setting("ss", "startSmoothness", 0, 0, 1),
        _Setting("es", "endSmoothness", 0, 0, 1),
        *_BOUNDS,
    ),
    "twist": (
        _Setting("sa", "startAngle", 0, None, None, -15, 15, "doubleAngle"),
        _Setting("ea", "endAngle", 0, None, None, -15, 15, "doubleAngle"),
        *_BOUNDS,
    ),
    "wave": (
        _Setting("amp", "amplitude", 0, None, None, -5, 5),
        _Setting("wav", "wavelength", 1, 0.1, None, 0.1, 10),
        _Setting("off", "offset", 0, None, None, -10, 10),
        _Setting("dr", "dropoff", 0, -1, 1),
        _Setting("dp", "dropoffPosition", 0, 0, 1),
        _Setting("mnr", "minRadius", 0, 0, None, 0, 10),
        _Setting("mxr", "maxRadius", 1, 0, None, 0, 10),
    ),
}
# The flags of `nonLinear` that go by the attributes of its types
SETTINGS = {
    name: setting.long_name
    for settings in _SETTINGS.values()
    for setting in settings
    for name in (setting.short_name, setting.long_name)
}
# What each of them takes, as Maya's errors call it
SETTING_KINDS = {
    setting.long_name: "angle" if setting.kind == "doubleAngle" else "float"
    for settings in _SETTINGS.values()
    for setting in settings
}


def non_linear(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    given: dict[str, Any],
) -> tuple[Node, list[str]]:
    """A bend, flare, sine, squash, twist or wave of shapes, `given` the
    values of its own attributes. Its handle goes around their box, turned as
    the first object named."""
    check_made(flags)
    check_flags("nonLinear", flags, ("name", "type", "defaultScale", "frontOfChain"))
    if flags.get("type") is None:
        raise RuntimeError("A deformer type was expected.")
    words = strings(args)
    members = _deformed_words(names, wiring(), words, flags)
    kind = str(flags["type"])
    settings = _SETTINGS.get(kind)
    if settings is None:
        raise RuntimeError("Could not create the specified deformer type.")
    for flag in given:
        if flag not in [setting.long_name for setting in settings]:
            raise NotImplementedError(f"nonLinear {kind} flag {flag}")
    linear = names.scene.units.size("linear")
    middle, size = span(named_corners(wiring(), words, parented=True))
    turn = None
    year = maya_year(names.scene.version)
    # Parts turn the handle up to Maya 2022
    if "." not in words[0] or year < 2025:
        turned, _ = names.one(words[0].partition(".")[0])
        if turned._is_shape and turned.parent is not None:
            turned = turned.parent
        if turned.type == "joint":
            raise NotImplementedError(f"nonLinear of {words[0]}, a joint")
        order = int(resolved(wiring(), turned.attr("rotateOrder")))
        matrix = rotation(three(wiring(), turned, "r"), order)
        angle = names.scene.units.size("angle")
        turn = [value / angle for value in maya_angles(matrix, 0)]
        if "." in words[0] and year > 2022 and any(turn):
            raise NotImplementedError(f"nonLinear of {words[0]}, turned, in {year}")
    name = names.scene._names().free(named(names, flags, kind))
    made: dict[str, Node] = {}

    def handle() -> None:
        shape_kind = f"deform{kind.capitalize()}"
        transform, shape = _handle(names, wiring, name, shape_kind)
        made["transform"], made["shape"] = transform, shape
        above = names.name(transform)
        place = [value / linear for value in middle]
        set_attr(wiring(), (f"{above}.translate", *place), {})
        if turn is not None:
            set_attr(wiring(), (f"{above}.rotate", *turn), {})
        if not flags.get("defaultScale"):
            # Maya takes both in centimetres for ones in the scene's unit
            set_attr(wiring(), (f"{above}.scale", *[max(size) / 2] * 3), {})
            width = f"{names.name(shape)}.handleWidth"
            set_attr(wiring(), (width, 0.55 * sorted(size)[1]), {})
        set_attr(wiring(), (f"{above}.showManipDefault", 7), {})

    front = bool(flags.get("frontOfChain"))
    node = deform_shapes(
        names, wiring, "nonLinear", name, members, front=front, before=handle
    )
    name = names.name(node)
    handle_name, shape_name = names.name(made["transform"]), names.name(made["shape"])
    for setting in settings:
        limits = {
            "defaultValue": setting.default or None,
            "minValue": setting.least,
            "maxValue": setting.most,
            "softMinValue": setting.soft_least,
            "softMaxValue": setting.soft_most,
        }
        add_attr(
            names.scene,
            names,
            {},
            (name,),
            {
                "internalSet": True,
                "cachedInternally": True,
                "keyable": True,
                "shortName": setting.short_name,
                "longName": setting.long_name,
                "attributeType": setting.kind,
                **{flag: value for flag, value in limits.items() if value is not None},
            },
        )
        plug = f"{name}.{setting.long_name}"
        if setting.long_name in given:
            value = float(given[setting.long_name])
            set_free(wiring(), node, setting.long_name, value, bounded=False)
        taken = f"{shape_name}.{setting.long_name}"
        connect_attr(names.scene, wiring(), (plug, taken), {})
    for source, destination in (
        (f"{shape_name}.deformerData", f"{name}.deformerData"),
        (f"{handle_name}.worldMatrix[0]", f"{name}.matrix"),
        (f"{name}.message", f"{handle_name}.specifiedManipLocation"),
    ):
        connect_attr(names.scene, wiring(), (source, destination), {})
    return made["transform"], [name, handle_name]


def non_linear_edit(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any], given: dict[str, Any]
) -> None:
    """Set the values of the attributes a non linear deformer adds, past
    their limits too."""
    check_flags("nonLinear", flags, ("edit",))
    node = deformer_named(wiring, args, "nonLinear")
    for flag in given:
        if flag not in node._specs() and node._short_name(flag) not in node._specs():
            raise NotImplementedError(f"nonLinear flag {flag} of {node.name}")
    if not all(settable(wiring, node.attr(flag)) for flag in given):
        raise RuntimeError("Problems occurred with dependency graph setup.")
    for flag, value in given.items():
        set_free(wiring, node, flag, float(value), bounded=False)


def non_linear_query(
    wiring: Wiring, args: tuple[Any, ...], given: dict[str, Any]
) -> float:
    """The value of an attribute a non linear deformer adds."""
    node = deformer_named(wiring, args, "nonLinear")
    if len(given) > 1:
        raise NotImplementedError("nonLinear query of several values")
    (flag,) = given
    if node._short_name(flag) not in node._specs():
        raise NotImplementedError(f"nonLinear flag {flag} of {node.name}")
    return float(_value(wiring, node, flag))


def tension(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> list[str]:
    """A tension deformer on shapes, its values those given."""
    check_made(flags)
    values = (
        "envelope",
        "smoothingIterations",
        "smoothingStep",
        "pinBorderVertices",
    )
    check_flags("tension", flags, ("name", *values))
    (name,) = make_deformer(names, wiring, "tension", args, flags)
    for flag in values:
        value = flags.get(flag)
        if value is not None:
            if flag in ("envelope", "smoothingStep"):
                value = single(min(max(float(value), 0.0), 1.0))
            set_attr(wiring(), (f"{name}.{flag}", value), {})
    return [name]


def _curves(names: Names, flags: dict[str, Any]) -> list[tuple[str, Node | None]]:
    """The words of `wire`, each with the transform of its curve, none for a
    mesh, which bends nothing."""
    found: list[tuple[str, Node | None]] = []
    for word in several(flags.get("wire")):
        word = str(word)
        if not names.find(word):
            raise RuntimeError(
                f"Found 0 matches for '{word}'.\nInvalid parameter for -wire flag."
            )
        node, _ = names.one(word)
        if not node.is_transform:
            raise NotImplementedError(f"wire along {word}, a {node.type}")
        shape = first_shape(node)
        if shape.type == "mesh":
            log.warning("Undeformable wire specified.")
            found.append((word, None))
            continue
        if shape.type != "nurbsCurve" or len(node.children) > 1:
            raise NotImplementedError(f"wire along {word}")
        found.append((word, node))
    return found


def _base_of(names: Names, wiring: Callable[[], Wiring], curve: Node) -> Node:
    """A hidden copy of a curve, where a wire finds it at rest."""
    made, _ = duplicate(names.scene, wiring(), (names.name(curve),), {})
    base, _ = names.one(made[0])
    base.rename(_free_name(names.scene, base, f"{curve.name}BaseWire"))
    set_attr(wiring(), (f"{names.name(base)}.visibility", False), {})
    return first_shape(base)


def wire_curves(wiring: Wiring, node: Node) -> list[Node]:
    """The curves a wire deformer bends what it takes along."""
    curves = []
    for index in _elements(wiring, node, "dw"):
        source = wiring.driver(node, f"dw[{index}]")
        if source is not None:
            curves.append(source.node)
    return curves


def _add_wires(
    names: Names,
    wiring: Callable[[], Wiring],
    name: str,
    curves: list[tuple[str, Node | None]],
    first: int = 0,
) -> None:
    """Bend what a wire deformer takes along more curves. A mesh takes an
    index too, and a curve the wire has."""
    had = set(wire_curves(wiring(), names.one(name)[0]))
    for index, (_, curve) in enumerate(curves, first):
        if curve is None or first_shape(curve) in had:
            continue
        set_attr(wiring(), (f"{name}.dropoffDistance[{index}]", 1), {})
        base = _base_of(names, wiring, curve)
        set_attr(wiring(), (f"{name}.scale[{index}]", 1), {})
        shape = names.name(first_shape(curve))
        for source, destination in (
            (names.name(base), f"{name}.baseWire[{index}]"),
            (shape, f"{name}.deformedWire[{index}]"),
        ):
            plugs = (f"{source}.worldSpace[0]", destination)
            connect_attr(names.scene, wiring(), plugs, {})


def _distances(flags: dict[str, Any]) -> dict[int, float]:
    """The `dropoffDistance` of each wire it names, by index."""
    given = flags.get("dropoffDistance")
    pairs = given if given and isinstance(given[0], (list, tuple)) else [given]
    return {int(pair[0]): float(pair[1]) for pair in pairs if pair}


_WIRE_VALUES = ("envelope", "crossingEffect", "localInfluence")


def _set_wire(wiring: Wiring, name: str, flags: dict[str, Any]) -> None:
    """Set the values given, past their limits too. Maya passes over
    distances under 0."""
    node, _ = wiring.names.one(name)
    for flag in _WIRE_VALUES:
        if flags.get(flag) is not None:
            value = float(flags[flag])
            if flag != "envelope":
                value = single(value)
            set_free(wiring, node, flag, value, bounded=False)
    for index, distance in _distances(flags).items():
        if distance < 0:
            continue
        # Kept in centimetres, though Maya shows it as it is
        kept = single(distance * wiring.names.scene.units.size("linear"))
        set_attr(wiring, (f"{name}.dropoffDistance[{index}]", kept), {})


def wire(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> tuple[list[str], list[str]]:
    """A wire deformer of shapes, or of nothing, along curves. Returns what
    Maya names and the curves it selects."""
    check_made(flags)
    handled = ("name", "wire", "groupWithBase", "dropoffDistance", *_WIRE_VALUES)
    check_flags("wire", flags, handled)
    if flags.get("groupWithBase"):
        raise NotImplementedError("wire with groupWithBase")
    curves = _curves(names, flags)
    (name,) = make_deformer(names, wiring, "wire", args, flags)
    _add_wires(names, wiring, name, curves)
    _set_wire(wiring(), name, flags)
    words = [word for word, _ in curves]
    return [name, *words], words


def wire_edit(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """Set the values of a wire deformer, or give it more curves."""
    check_flags("wire", flags, ("edit", "wire", "dropoffDistance", *_WIRE_VALUES))
    node = deformer_named(wiring(), args, "wire")
    curves = _curves(names, flags)
    values = [flag for flag in _WIRE_VALUES if flags.get(flag) is not None]
    values += [f"dropoffDistance[{index}]" for index in _distances(flags)]
    if not all(settable(wiring(), node.attr(value)) for value in values):
        # With one locked or connected Maya only copies the curves
        for _, curve in curves:
            if curve is not None:
                _base_of(names, wiring, curve)
        return
    name = names.name(node)
    first = max(_elements(wiring(), node, "dw"), default=-1) + 1
    _add_wires(names, wiring, name, curves, first)
    _set_wire(wiring(), name, flags)


def wire_query(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """The curves of a wire deformer, their number, or one of its values."""
    node = deformer_named(wiring, args, "wire")
    if "dropoffDistance" in flags:
        raise RuntimeError("Invalid parameter for -dropoffDistance flag.")
    check_flags("wire", flags, ("query", "wire", "wireCount", *_WIRE_VALUES))
    asked = [flag for flag in flags if flag != "query" and flags[flag]]
    if len(asked) != 1:
        raise NotImplementedError("wire query of several flags")
    (flag,) = asked
    if flag in _WIRE_VALUES:
        return float(_value(wiring, node, flag))
    curves = [curve.name for curve in wire_curves(wiring, node)]
    return len(curves) if flag == "wireCount" else curves or None
