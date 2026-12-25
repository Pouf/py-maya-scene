"""Commands on attributes, `getAttr`, `listAttr` and `attributeQuery`."""

from __future__ import annotations

from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any, Callable

from ..attribute_paths import path_name
from ..binary import geometry as geo
from ..binary.scene_chunks import ARRAY_SIZES, Xform
from ..models.attribute import _overlap
from ..resolvers.attribute_names import short_attribute_name
from ..resolvers.attribute_specs import INT_KINDS, NUMBER_KINDS
from ..resolvers.file_attributes import file_attribute_names, maya_year
from ..resolvers.type_details import (
    AttributeDetails,
    attribute_details,
    attribute_order,
)
from ..units import CONVERSION_TICKS, TICKS_PER_SECOND, frames_per_second
from .connections import CONVERSIONS, Plug, instanced, plug_at
from .curves import Curve
from .flags import check_flags, strings
from .nodes import (
    absent_attributes,
    check_plug,
    has_attribute,
    having,
    is_a,
    long_name,
    owner,
    unaliased,
)
from .primitives import created

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..resolvers.attribute_specs import AttributeSpec
    from .connections import Wiring
    from .names import Names

# Kinds of value Maya names otherwise
_TYPE_NAMES = {
    "linear": "doubleLinear",
    "angle": "doubleAngle",
    "flinear": "floatLinear",
    "fangle": "floatAngle",
}
# What `getAttr` raises for a compound it cannot show as numbers
_MIXED = "The attribute is compound with mixed type elements."
# Kinds of plug that take the data of any plug connected to them
_ANY_KINDS = frozenset(("any", "other"))
# Kinds of data `getAttr` shows nothing of, and the types of added data of
# no kind of their own that it shows nothing of
_HIDDEN_KINDS = frozenset(("mesh", "nurbsCurve", "nurbsSurface"))
_HIDDEN_DATA = frozenset(
    "Int64Array matrixArray lattice reflectanceRGB spectrumRGB".split()
)
# Multis of ids their node keeps, by node type. Files store every id but 0
_KEPT_IDS = {"displayLayerManager": "dli", "renderLayerManager": "rlmi"}
# The matrices a DAG node computes, by short name
_MATRICES = frozenset(("m", "im", "xm", "wm", "wim", "pm", "pim"))
# The plugs a chain of connections went through
Seen = frozenset


def _plug(names: Names, text: str) -> Attribute:
    """The attribute a command names as `node.attribute`."""
    node_name, _, attribute = text.partition(".")
    check_plug(text)
    node, path = owner(names, node_name, attribute)
    if attribute and not has_attribute(node, attribute):
        attribute = unaliased(node, attribute)
    if attribute and node.is_transform and not has_attribute(node, attribute):
        # Maya takes the attribute of the one shape that has it
        shapes = [
            c for c in node.children if c._is_shape and has_attribute(c, attribute)
        ]
        if len(shapes) == 1:
            node, path = shapes[0], f"{path}|{shapes[0].name}"
    if not attribute or not has_attribute(node, attribute):
        raise ValueError(f"No object matches name: {text}")
    short = short_attribute_name(node.type, attribute, node._added_names)
    found = node.attr(instanced(plug_at(node, path, short)))
    if found._unindexed_multi(len(found._path) - 1):
        # An attribute of the elements of a multi, with no element named
        raise ValueError(f"No object matches name: {text}")
    return found


def _drivers(wiring: Wiring, attribute: Attribute) -> list[tuple[Attribute, Plug]]:
    """The connections that drive the attribute, one of its parents or of
    its children, as the driven attribute and the plug driving it."""
    node = attribute.node
    found = []
    for _, source, destination in wiring.entries(node):
        if destination.node is not node:
            continue
        try:
            driven = node.attr(instanced(destination))
        except ValueError:  # a name no attribute can have
            continue
        if _overlap(attribute._path, driven._path):
            found.append((driven, source))
    return found


def _converts(attribute: Attribute) -> bool:
    """Whether the plug is the output of a conversion node, which Maya puts
    between two plugs of different units."""
    return attribute.node.type in CONVERSIONS and attribute.name == "o"


def _conversion_numbers(wiring: Wiring, output: Attribute, seen: Seen) -> list[float]:
    """The numbers the output of a conversion node gives, one per child of
    its input, in the units connections pass."""
    node = output.node
    factor = float(node.attr("cf").value)
    for driven, source in _drivers(wiring, node.attr("i")):
        if driven.name != "i":
            continue
        driver = source.node.attr(instanced(source))
        spec = driver.spec
        drivers = [driver]
        if spec is not None and spec.children:
            drivers = [_child(driver, name) for name in spec.children]
        numbers = []
        for plug in drivers:
            number = internal(wiring, plug, seen)
            if plug.spec is not None and plug.spec.kind == "time":
                number *= CONVERSION_TICKS / TICKS_PER_SECOND
            number *= factor
            if node.type == "unitToTimeConversion":
                number *= TICKS_PER_SECOND / CONVERSION_TICKS
            numbers.append(number)
        return numbers
    raise NotImplementedError(f"{output} has no connected input")


def _curve_output(attribute: Attribute) -> bool:
    """Whether the plug is the output of an animation curve."""
    return attribute.node.type.startswith("animCurve") and attribute.name == "o"


def _curve_value(wiring: Wiring, output: Attribute) -> Any:
    """The output of an animation curve, at the time `getAttr -time` asks,
    else at the time the file was saved at, or for a curve of no time at
    the value its input gets."""
    node = output.node
    curve = Curve(node)
    given = node.attr("i")
    if curve.timed:
        if _drivers(wiring, given):
            raise NotImplementedError(f"{output} is not stored, Maya computes it")
        frames = wiring.time
        if frames is None:
            time = wiring.names.one("time1")[0].attr("o")
            if not time._exact_records():
                raise NotImplementedError(f"{output} is not stored, Maya computes it")
            frames = time.value
        number = frames / frames_per_second(node.scene.units.time)
    else:
        number = float(resolved(wiring, given))
    spec = output.spec
    kind = spec.kind if spec is not None and spec.kind in NUMBER_KINDS else None
    return output._convert(curve.value(number), kind, True)


def _held(wiring: Wiring, attribute: Attribute) -> Any:
    """The value of a plug nothing drives, the one the file stores, or the
    one Maya computes where the file tells it."""
    spec = attribute.spec
    node = attribute.node
    if _curve_output(attribute):
        return _curve_value(wiring, attribute)
    if node.type.startswith("animBlendNode") or node.type == "animLayer":
        from .layers import computes as blended
        from .layers import output as blend

        if blended(attribute):
            return blend(wiring, attribute)
    if (
        node.type == "nurbsCurve"
        and spec is not None
        and spec.short_name in _CURVE_SHAPE
    ):
        curve = _curve_of(wiring, node)
        if curve is not None:
            return getattr(curve, _CURVE_SHAPE[spec.short_name])
    if spec is not None and spec.short_name == "jt" and node.type == "joint":
        # The axes a joint turns about, from one switch per axis
        free = []
        for axis in "xyz":
            if resolved(wiring, node.attr(f"jt{axis}")):
                free.append(axis)
        return "".join(free)
    if spec is not None and _KEPT_IDS.get(node.type) == spec.short_name:
        index = attribute._path[-1][1]
        stored = node.attr(spec.short_name)._element_indices()
        if index is not None and index[0] not in stored:
            return attribute._default(spec.short_name)
    if spec is not None and not spec.storable and attribute._is_numeric():
        if node._added(spec.short_name) is not None:
            # No node computes an attribute a file added, it keeps its default
            return attribute._default(spec.short_name)
    if spec is not None and spec.short_name in _MATRICES and node.is_dag:
        # Transforms read the values that place them through this module
        from .transforms import plug_matrix

        return plug_matrix(wiring, attribute)
    return attribute.value


def _child(attribute: Attribute, name: str) -> Attribute:
    return attribute.node.attr(f"{attribute.name}.{name}")


def _matching_child(
    driven: Attribute, attribute: Attribute, driver: Attribute
) -> Attribute:
    """The child of `driver` that drives `attribute`, a child of the
    connected `driven`. Children go by position."""
    children = driven.spec.children if driven.spec is not None else ()
    sources = driver.spec.children if driver.spec is not None else ()
    name, index = attribute._path[-1]
    direct = len(attribute._path) == len(driven._path) + 1 and index is None
    if not direct or name not in children or len(sources) != len(children):
        raise NotImplementedError(f"{attribute} is under a connected attribute")
    return _child(driver, sources[children.index(name)])


def _visited(attribute: Attribute, seen: Seen) -> Seen:
    """`seen` with the plug, refused when the connections come back to it."""
    key = (id(attribute.node), attribute.name)
    if key in seen:
        raise NotImplementedError(f"{attribute} is in a loop of connections")
    return seen | {key}


def internal(wiring: Wiring, attribute: Attribute, seen: Seen = frozenset()) -> float:
    """The number of a plug in the units connections pass, centimetres,
    radians and ticks."""
    node = attribute.node
    if _converts(attribute):
        numbers = _conversion_numbers(wiring, attribute, seen)
        if len(numbers) != 1:
            raise NotImplementedError(f"{attribute} is not one number")
        return numbers[0]
    spec = attribute.spec
    if spec is not None and spec.kind in _ANY_KINDS:
        number = _passed(wiring, attribute, seen)
        if not isinstance(number, float):
            raise NotImplementedError(f"{attribute} is not one number")
        return number
    value = resolved(wiring, attribute, seen)
    if spec is None or spec.kind not in NUMBER_KINDS or isinstance(value, list):
        raise NotImplementedError(f"{attribute} is not one number")
    return float(value) * node.scene.units.size(spec.kind)


def _given(wiring: Wiring, attribute: Attribute, driver: Attribute, seen: Seen) -> Any:
    """The value a plug gets from the plug connected to it."""
    spec = attribute.spec
    other = driver.spec
    told = _converts(driver) or _curve_output(driver)
    if other is not None and other.short_name in _MATRICES and driver.node.is_dag:
        from .transforms import plug_matrix

        return plug_matrix(wiring, driver)
    if driver.node.type.startswith("animBlendNode") or driver.node.type == "animLayer":
        # Files hold the outputs of layers and their blend nodes, Maya
        # computes them
        from .layers import computes as blended
        from .layers import output as blend

        if blended(driver):
            return blend(wiring, driver)
    if driver.node.type.endswith("Constraint"):
        # Constraints place transforms through the transforms module
        from .constraints import computes, output

        if computes(driver):
            return output(wiring, driver)
    if other is None or not (other.storable or told):
        raise NotImplementedError(f"{driver} drives {attribute}, Maya computes it")
    if spec is not None and spec.kind == other.kind and not _converts(driver):
        return resolved(wiring, driver, seen)
    if spec is not None and spec.children and _converts(driver):
        numbers = _conversion_numbers(wiring, driver, seen)
        if len(numbers) != len(spec.children):
            raise NotImplementedError(f"{driver} drives {attribute}, of another kind")
        values = []
        for name, number in zip(spec.children, numbers):
            child = _child(attribute, name)
            kind = child.spec.kind if child.spec is not None else None
            values.append(child._convert(number, kind, True))
        return tuple(values)
    if spec is not None and spec.children and len(other.children) == len(spec.children):
        # Compounds of other kinds of number, `double3` into `float3`
        values = []
        for name, source in zip(spec.children, other.children):
            child = _child(attribute, name)
            values.append(_given(wiring, child, _child(driver, source), seen))
        return tuple(values)
    number = internal(wiring, driver, seen)
    if spec is None:
        # A plug of no unit takes the number as it comes
        return number
    if spec.kind in NUMBER_KINDS:
        return attribute._convert(number, spec.kind, True)
    if number or not spec.children or other.kind not in _ANY_KINDS:
        raise NotImplementedError(f"{driver} drives {attribute}, of another kind")
    # The placeholder of a reference that is not loaded gives each child zero
    zeros = []
    for name in spec.children:
        child = _child(attribute, name)
        kind = child.spec.kind if child.spec is not None else None
        zeros.append(child._convert(0.0, kind, True))
    return tuple(zeros)


# Short names of the plugs the limits of a transform bound
_LIMITED = frozenset(a + b for a in "trs" for b in ("", "x", "y", "z"))


def within_limits(attribute: Attribute, value: Any) -> Any:
    """The numbers of a translate, rotate or scale plug of a transform,
    brought within its limits that are on. Maya bounds what the plug is
    given and what drives it."""
    node = attribute.node
    spec = attribute.spec
    if spec is None or spec.short_name not in _LIMITED or not node.is_transform:
        return value
    several = isinstance(value, (list, tuple))
    if bool(spec.children) != several:
        return value
    kept = []
    for short, number in zip(
        spec.children or (spec.short_name,), value if several else [value]
    ):
        if node.attr(f"m{short}e").value:
            number = max(number, node.attr(f"m{short}l").value)
        if node.attr(f"x{short}e").value:
            number = min(number, node.attr(f"x{short}l").value)
        kept.append(number)
    if several:
        return type(value)(kept)
    return kept[0]


def resolved(wiring: Wiring, attribute: Attribute, seen: Seen = frozenset()) -> Any:
    """The value of a plug as `Attribute.value` gives it, read from the plug
    that drives it when a connection does."""
    seen = _visited(attribute, seen)
    path = attribute._path
    drivers = _drivers(wiring, attribute)
    if not drivers:
        return _held(wiring, attribute)
    upper = [pair for pair in drivers if len(pair[0]._path) <= len(path)]
    if upper and len(drivers) > 1 and wiring.time is not None:
        # Maya then computes the plug again, by a rule that was not found
        raise NotImplementedError(f"{attribute} is driven twice, at another time")
    if len(upper) == len(drivers):
        # A connection into the plug and one into a compound above it can
        # both be there. Maya shows what the one made last gives. With
        # connections below too, each child goes by its own
        driven, source = drivers[-1]
        driver = source.node.attr(instanced(source))
        if driven._path == path:
            return within_limits(attribute, _given(wiring, attribute, driver, seen))
        if len(driven._path) < len(path) and _converts(driver):
            # A child of a compound a conversion node drives
            children = driven.spec.children if driven.spec is not None else ()
            name, index = path[-1]
            direct = len(path) == len(driven._path) + 1 and index is None
            if not direct or name not in children:
                raise NotImplementedError(f"{attribute} is under a connected attribute")
            given = _given(wiring, driven, driver, seen)[children.index(name)]
            return within_limits(attribute, given)
        if len(driven._path) < len(path):
            child = _matching_child(driven, attribute, driver)
            return within_limits(attribute, _given(wiring, attribute, child, seen))
        raise NotImplementedError(f"{attribute} has connected elements")
    spec = attribute.spec
    if spec is None or not spec.children or attribute._is_array():
        raise NotImplementedError(f"{attribute} has connected elements")
    values = []
    for child in spec.children:
        values.append(resolved(wiring, _child(attribute, child), seen))
    return tuple(values)


def _through(wiring: Wiring, driver: Attribute, seen: Seen) -> Any:
    """What a plug that takes any data shows of the plug driving it. Numbers
    come in the units connections pass, times in seconds."""
    spec = driver.spec
    if spec is None or driver._is_array():
        raise NotImplementedError(f"{driver} drives a plug of any type")
    if spec.kind == "message":
        return None
    if spec.kind in NUMBER_KINDS:
        return _passed_number(wiring, driver, seen)
    if not spec.children:
        return _shown(wiring, driver, seen)
    numbers = []
    for name in spec.children:
        child = _child(driver, name)
        kind = child.spec.kind if child.spec is not None else None
        if child._is_array() or not (kind == "message" or kind in NUMBER_KINDS):
            raise RuntimeError(_MIXED)
        if kind == "message":
            numbers.append(0.0)
        elif kind == "time":
            # The time of a compound stays in the scene's unit
            numbers.append(float(resolved(wiring, child, seen)))
        else:
            numbers.append(internal(wiring, child, seen))
    return [tuple(numbers)]


def _passed_number(wiring: Wiring, attribute: Attribute, seen: Seen) -> float:
    number = internal(wiring, attribute, seen)
    if attribute.spec is not None and attribute.spec.kind == "time":
        return number / TICKS_PER_SECOND
    return number


def _passed(wiring: Wiring, attribute: Attribute, seen: Seen) -> Any:
    """What `getAttr` answers for a plug that takes any data, what the plug
    driving it gives, else the number the file stores for it."""
    seen = _visited(attribute, seen)
    for driven, source in _drivers(wiring, attribute):
        if driven._path != attribute._path:
            raise NotImplementedError(f"{attribute} is under a connected attribute")
        return _through(wiring, source.node.attr(instanced(source)), seen)
    if not _details(attribute).writable:
        raise NotImplementedError(f"{attribute} is not stored, Maya computes it")
    if not attribute._exact_records():
        return None
    try:
        number = attribute._stored_numbers(attribute.node.scene._storage.internal_units)
    except KeyError:
        number = None
    if number is None or isinstance(number, list):
        raise NotImplementedError(f"{attribute} holds data that is not decoded yet")
    return float(number)


def _element_number(wiring: Wiring, element: Attribute, seen: Seen) -> float:
    """The number of an element of a multi, which `getAttr` wants each
    element to be."""
    kind = element.spec.kind if element.spec is not None else None
    if kind in NUMBER_KINDS:
        return float(resolved(wiring, element, seen))
    if kind in _ANY_KINDS:
        number = _passed(wiring, element, seen)
        if isinstance(number, float):
            return number
    raise RuntimeError(_MIXED)


def _indices(wiring: Wiring, attribute: Attribute) -> list[int]:
    """The indices of the elements Maya has of a multi named with no index,
    those the file sets or connects."""
    node = attribute.node
    stored = attribute._element_indices()
    if stored and attribute._in_internal_multi():
        raise NotImplementedError(f"{attribute} is kept by the node")
    indices = set(stored)
    level = len(attribute._path) - 1
    for _, source, destination in wiring.entries(node):
        for plug in (source, destination):
            if plug.node is not node:
                continue
            try:
                path = node.attr(instanced(plug))._path
            except ValueError:  # a name no attribute can have
                continue
            if len(path) <= level or not _overlap(attribute._path, path):
                continue
            index = path[level][1]
            if index is not None:
                indices.add(index[0])
    return sorted(indices)


def _elements(wiring: Wiring, attribute: Attribute, seen: Seen) -> tuple[float, ...]:
    """The numbers `getAttr` gives for a multi named with no index, one for
    each element Maya has."""
    node = attribute.node
    numbers = []
    for index in _indices(wiring, attribute):
        element = node.attr(f"{attribute.name}[{index}]")
        numbers.append(_element_number(wiring, element, seen))
    return tuple(numbers)


def _compound(wiring: Wiring, attribute: Attribute, seen: Seen) -> tuple[Any, ...]:
    """The numbers `getAttr` gives for a compound, one for each child. A
    multi and a message count for zero, other children are refused. Whole
    numbers stay whole when every child holds one, booleans likewise."""
    assert attribute.spec is not None  # the caller read its kind
    numbers = []
    kinds = set()
    for name in attribute.spec.children:
        child = _child(attribute, name)
        kind = child.spec.kind if child.spec is not None else None
        if kind is None or kind in _ANY_KINDS:
            raise NotImplementedError(f"{child} takes any data")
        if kind == "bool" or kind in INT_KINDS:
            kinds.add(int if kind in INT_KINDS else bool)
        else:
            kinds.add(float)
        if child._is_array() or kind == "message":
            numbers.append(0)
        elif kind in NUMBER_KINDS:
            numbers.append(resolved(wiring, child, seen))
        else:
            raise RuntimeError(_MIXED)
    shown = kinds.pop() if len(kinds) == 1 else float
    return tuple(shown(number) for number in numbers)


def _shown(wiring: Wiring, attribute: Attribute, seen: Seen = frozenset()) -> Any:
    """What `getAttr` answers for a plug."""
    spec = attribute.spec
    kind = spec.kind if spec is not None else None
    if kind == "message":
        raise RuntimeError("Message attributes have no data values.")
    if attribute.node.type.endswith("Constraint"):
        # What a constraint gives, read on the constraint itself
        from .constraints import computes, output

        if computes(attribute):
            found = output(wiring, attribute)
            return [found] if isinstance(found, tuple) else found
    if attribute._is_array():
        if spec is not None and _KEPT_IDS.get(attribute.node.type) == spec.short_name:
            # Maya shows the ids it keeps as empty elements, as it computes them
            raise NotImplementedError(f"{attribute} is kept by the node")
        if spec is not None and spec.kind in NUMBER_KINDS and not spec.storable:
            if not attribute._element_indices() and not _drivers(wiring, attribute):
                # Numbers Maya computes
                raise NotImplementedError(
                    f"{attribute} is not stored, Maya computes it"
                )
        return [_elements(wiring, attribute, seen)]
    if kind in _HIDDEN_KINDS:
        return None
    if spec is not None and kind == "data":
        added = attribute.node._added(spec.short_name)
        if added is None or added.data_type in _HIDDEN_DATA:
            return None
        raise NotImplementedError(f"{attribute} holds data that is not decoded yet")
    if kind in _ANY_KINDS:
        if kind == "other" and spec is not None and not spec.storable:
            if not _drivers(wiring, attribute):
                # A generic output, which Maya computes
                raise NotImplementedError(
                    f"{attribute} is not stored, Maya computes it"
                )
        return _passed(wiring, attribute, seen)
    if kind == "compound":
        return [_compound(wiring, attribute, seen)]
    value = resolved(wiring, attribute, seen)
    if value == "" and spec is not None and spec.short_name == "bnm":
        # Maya shows an empty bin membership as nothing
        return None
    if value == [] and kind in ARRAY_SIZES:
        # Maya shows an empty array as nothing
        return None
    if value is None and spec is not None and kind in ("matrix", "fltMatrix"):
        added = attribute.node._added(spec.short_name)
        if added is not None and added.data_type is None:
            # A matrix attribute starts as the identity, matrix data as nothing
            return [float(row == column) for row in range(4) for column in range(4)]
    if value is None and spec is not None and spec.short_name == "gcl":
        # The components of an object group, none until a set takes some
        return []
    if isinstance(value, Xform):
        from .transforms import xform_matrix

        return xform_matrix(value)
    # The numbers of a compound come as one tuple in a list
    if isinstance(value, tuple):
        return [value]
    return value


def _type_name(attribute: Attribute) -> str:
    spec = attribute.spec
    if spec is None or spec.kind in _ANY_KINDS:
        raise NotImplementedError("the type of an attribute of an unknown kind")
    if spec.kind == "message":
        return "message"
    if spec.kind == "compound" or attribute._is_array():
        return "TdataCompound"
    if spec.kind == "data":
        added = attribute.node._added(spec.short_name)
        if added is None or added.data_type is None:
            raise NotImplementedError("the type of the data of the attribute")
        return added.data_type
    return _TYPE_NAMES.get(spec.kind, spec.kind)


def _enum_fields(names: str) -> dict[int, str]:
    """The fields of an enum by value, from names as `addAttr -enumName`
    takes them, as `low:mid=5:high`."""
    fields = {}
    value = 0
    for part in names.split(":"):
        name, equals, number = part.partition("=")
        if equals:
            value = int(number)
        fields[value] = name
        value += 1
    return fields


def _details(attribute: Attribute) -> AttributeDetails:
    """What neither the spec nor the value of an attribute tells."""
    node = attribute.node
    spec = attribute.spec
    if spec is None:
        return AttributeDetails()
    added = node._added(spec.short_name)
    if added is None:
        details = attribute_details(node.type, node.scene.version)
        return details.get(spec.short_name, AttributeDetails())
    type_name = None
    if added.kind in ("matrix", "fltMatrix") and added.data_type is None:
        type_name = added.kind
    return AttributeDetails(
        type_name,
        added.hidden,
        added.readable,
        added.writable,
        True,
        added.used_as_color,
        added.enum_names,
        added.soft_minimum,
        added.soft_maximum,
        False,
        not added.index_matters,
        added.disconnect_behaviour,
    )


def locked_above(attribute: Attribute) -> bool:
    """Whether the plug is locked, or a multi it is an element of or under
    one of."""
    if attribute.locked:
        return True
    path = attribute._path
    for level, (name, index) in enumerate(path):
        if index is not None:
            multi = path_name([*path[:level], (name, None)])
            if attribute.node.attr(multi).locked:
                return True
    return False


def locked_around(attribute: Attribute) -> bool:
    """Whether the plug, one above it or one under it is locked. Each keeps
    Maya from setting it."""
    if locked_above(attribute):
        return True
    spec = attribute.spec
    if spec is None or attribute._is_array():
        return False
    for name in spec.children:
        if locked_around(_child(attribute, name)):
            return True
    return False


_GET_FLAGS = (
    "time",
    "lock",
    "keyable",
    "channelBox",
    "settable",
    "type",
    "asString",
    "multiIndices",
    "size",
    "silent",
)


def get_attr(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("getAttr", flags, _GET_FLAGS)
    (name,) = strings(args)
    node_name, _, attribute_name = name.partition(".")
    if len(having(wiring.names, node_name, attribute_name)) > 1:
        # Maya gives the value of each
        raise NotImplementedError(f"getAttr of {name}, which several plugs have")
    attribute = _plug(wiring.names, name)
    spec = attribute.spec
    if flags.get("time") is not None:
        # The value at that time, plugs no curve drives keep theirs
        wiring.time = float(flags["time"])
        try:
            return get_attr(
                wiring, args, {k: v for k, v in flags.items() if k != "time"}
            )
        finally:
            wiring.time = None
    if flags.get("lock"):
        return locked(wiring, attribute)
    # A proxy answers for the plug it stands for. Maya 2022 tells whether
    # the proxy itself is keyable or in the channel box
    followed = bool(flags.get("settable"))
    if flags.get("keyable") or flags.get("channelBox"):
        followed = followed or maya_year(attribute.node.scene.version) > 2022
    stood = stands_for(wiring, attribute) if followed else None
    if stood is not None:
        attribute = stood
    if flags.get("keyable"):
        return attribute.keyable
    if flags.get("channelBox"):
        return attribute.channel_box
    if flags.get("settable"):
        return _settable(wiring, attribute)
    if flags.get("type"):
        return _type_name(attribute)
    if flags.get("size"):
        held = _held_size(wiring, attribute)
        if held is not None:
            return held
        return len(_indices(wiring, attribute)) if attribute._is_array() else 1
    if flags.get("multiIndices"):
        return (_indices(wiring, attribute) or None) if attribute._is_array() else None
    if flags.get("asString"):
        names = _details(attribute).enum_names
        if spec is None or spec.kind != "enum" or names is None:
            raise NotImplementedError("getAttr asString but on a named enum value")
        value = resolved(wiring, attribute)
        if value not in _enum_fields(names):
            raise NotImplementedError("getAttr asString but on a named enum value")
        return _enum_fields(names)[value]
    return _shown(wiring, attribute)


# The colours and the UVs of a set of a mesh, by short names
_SET_LISTS = ([("clst", True), ("clsp", False)], [("uvst", True), ("uvsp", False)])


# What a curve shape tells of its curve, by short name
_CURVE_SHAPE = {"d": "degree", "s": "spans", "f": "form"}


def _curve_of(wiring: Wiring, node: Node) -> geo.NurbsCurve | None:
    """The curve a curve shape stores, or its creator node makes."""
    source = wiring.driver(node, "cr", "create")
    if source is not None:
        made = created(wiring, source.node)
        found = None if made is None else made.geometry
        return found if isinstance(found, geo.NurbsCurve) else None
    found = node._record.geometry()
    return found if isinstance(found, geo.NurbsCurve) else None


def _held_size(wiring: Wiring, attribute: Attribute) -> int | None:
    """How many colours or UVs a set of a mesh with no history holds, which
    a `.mb` keeps in the mesh's own record, None for another plug."""
    node = attribute.node
    path = attribute._path
    held = [(name, index is not None) for name, index in path]
    if (
        node.type != "mesh"
        or held not in _SET_LISTS
        or _drivers(wiring, node.attr("i"))
    ):
        return None
    mesh = node._record.geometry()
    if not isinstance(mesh, geo.Mesh):
        return None
    multi, element = path[0]
    if element is None or element[0] != element[1]:
        return None
    index = element[0]
    leaf = "clsn" if multi == "clst" else "uvsn"
    name = node.attr(f"{multi}[{index}].{leaf}").value
    if multi == "clst":
        for kept in mesh.colour_sets:
            if kept[0] == name:
                return len(kept[2]) // 4
    else:
        for kept in mesh.uv_sets:
            if kept[0] == name:
                return len(kept[1]) // 2
    return 0


def mirrored(wiring: Wiring, attribute: Attribute) -> Attribute | None:
    """The plug a proxy attribute stands for, the one that drives it, None
    for another attribute."""
    spec = attribute.spec
    if spec is None:
        return None
    if not _is_proxy(attribute):
        return None
    found = wiring.into(attribute)
    if found is None:
        return None
    return found[1].node.attr(instanced(found[1]))


def _is_proxy(attribute: Attribute) -> bool:
    spec = attribute.spec
    if spec is None:
        return False
    added = attribute.node._added(spec.short_name)
    return added is not None and added.used_as_proxy


def stands_for(wiring: Wiring, attribute: Attribute) -> Attribute | None:
    """The plug at the end of the proxies an attribute goes through, None
    for an attribute that is no proxy."""
    found = None
    stood = mirrored(wiring, attribute)
    while stood is not None:
        found = stood
        stood = mirrored(wiring, stood)
    return found


def locked(wiring: Wiring, attribute: Attribute) -> bool:
    """Whether a plug is locked. A proxy shares the lock of the plug it
    stands for, which holds it."""
    stood = stands_for(wiring, attribute)
    return attribute.locked if stood is None else stood.locked


def _settable(wiring: Wiring, attribute: Attribute) -> bool:
    """Whether `setAttr` takes a value for the plug. An animated plug
    stays settable."""
    for _, source in _drivers(wiring, attribute):
        if not is_a(source.node, "animCurve"):
            return False
    return not locked_around(attribute)


def _listed(node: Node) -> list[tuple[str, str]]:
    """The attributes of the node in Maya's order, as `listAttr` names them,
    each with its path by short names. An attribute of the elements of a
    multi goes by the multis it is in."""
    specs = node._specs()
    absent = absent_attributes(node)
    ordered = []
    known = set()
    for short_name in attribute_order(node.type, node.scene.version):
        if short_name in specs and short_name not in known:
            known.add(short_name)
            ordered.append(short_name)
    # Attributes of types with no known order, then those the file adds
    ordered += [short_name for short_name in specs if short_name not in known]
    found = []
    for short_name in ordered:
        if short_name in absent:
            continue
        names = [short_name]
        multis = []
        parent = specs[short_name].parent
        while parent is not None and parent in specs:
            names.append(parent)
            if specs[parent].multi:
                multis.append(parent)
            parent = specs[parent].parent
        shown = [long_name(node, short) for short in reversed(multis)]
        shown.append(long_name(node, short_name))
        found.append((".".join(shown), ".".join(reversed(names))))
    return found


_LIST_FLAGS = (
    "userDefined",
    "keyable",
    "locked",
    "unlocked",
    "channelBox",
    "scalar",
    "hasData",
    "string",
    "shortNames",
    "visible",
    "settable",
    "category",
    "multi",
)


def _scalar(attribute: Attribute) -> bool:
    """Whether the attribute holds one number, which `listAttr -scalar`
    lists. Maya counts its addresses as numbers."""
    spec = attribute.spec
    if spec is None or spec.children:
        return False
    if spec.kind == "other":
        return _details(attribute).type_name == "addr"
    return spec.kind in NUMBER_KINDS


def _under(node: Node) -> dict[str, list[str]]:
    """The attributes under each attribute of a node in Maya's order, by
    short names, the attributes with no parent under an empty name."""
    specs = node._specs()
    found: dict[str, list[str]] = {}
    for _, path in _listed(node):
        short = path.rpartition(".")[2]
        found.setdefault(specs[short].parent or "", []).append(short)
    return found


def _list_plug(
    wiring: Wiring, node: Node, start: Attribute, flags: dict[str, Any]
) -> list[str]:
    """`listAttr` of a plug, the attribute then those under it. With
    `multi` a multi gives its elements, those the file sets or connects,
    each by its alias when it has one. A name is the multis the attribute
    is in, then its own."""
    specs = node._specs()
    under = _under(node)
    short_names = bool(flags.get("shortNames"))
    aliases = {target: alias for alias, target in node.aliases().items()}
    listed: list[str] = []

    def label(short: str) -> str:
        return short if short_names else long_name(node, short)

    def element(path: str, shown: list[str], whole: list[str], short: str) -> None:
        listed.append(aliases.get(".".join(whole), ".".join(shown)))
        kept = shown if specs[short].multi else shown[:-1]
        for child in under.get(short, []):
            walk(f"{path}.{child}", kept, whole, child)

    def walk(path: str, shown: list[str], whole: list[str], short: str) -> None:
        if not specs[short].multi:
            element(
                path, [*shown, label(short)], [*whole, long_name(node, short)], short
            )
            return
        if not flags.get("multi"):
            # The multi as a whole, by its name
            names = [*whole, long_name(node, short)]
            named = ".".join(names)
            if any(target.startswith(f"{named}[") for target in aliases):
                raise NotImplementedError(f"listAttr of the aliased multi {path}")
            element(path, [*shown, label(short)], names, short)
            return
        for index in _indices(wiring, node.attr(path)):
            element(
                f"{path}[{index}]",
                [*shown, f"{label(short)}[{index}]"],
                [*whole, f"{long_name(node, short)}[{index}]"],
                short,
            )

    path = ""
    shown: list[str] = []
    whole: list[str] = []
    steps = start._path
    for place, (short, index) in enumerate(steps):
        text = short
        if index is not None:
            if index[0] != index[1]:
                raise NotImplementedError(f"listAttr of a range of {start}")
            text += f"[{index[0]}]"
        path = f"{path}.{text}" if path else text
        if place == len(steps) - 1:
            if index is None:
                walk(path, shown, whole, short)
            else:
                element(
                    path,
                    [*shown, f"{label(short)}[{index[0]}]"],
                    [*whole, f"{long_name(node, short)}[{index[0]}]"],
                    short,
                )
            break
        suffix = "" if index is None else f"[{index[0]}]"
        whole.append(long_name(node, short) + suffix)
        if specs[short].multi:
            shown.append(label(short) + suffix)
    return listed


def list_attr(
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    wiring: Callable[[], Wiring],
) -> list[str] | None:
    """`wiring` is read for plugs, for `multi` and for locks only."""
    check_flags("listAttr", flags, _LIST_FLAGS)
    words = strings(args)
    if any("." in word for word in words):
        if set(flags) - {"multi", "shortNames"}:
            raise NotImplementedError(f"listAttr of a plug with {sorted(flags)}")
        found = []
        for word in words:
            if "." not in word:
                raise NotImplementedError("listAttr of plugs and nodes")
            # Every element, as with no index
            start = _plug(wiring().names, word.replace("[*]", ""))
            found += _list_plug(wiring(), start.node, start, flags)
        return found or None
    nodes = []
    for name in words:
        nodes += names.pick(name)
    if flags.get("multi"):
        if set(flags) - {"multi", "shortNames", "string"} or "string" not in flags:
            # Maya lists the elements its session made, which no file tells
            raise NotImplementedError("listAttr multi of every attribute")
        found = []
        for node, _ in nodes:
            for short in _under(node).get("", []):
                shown = long_name(node, short)
                if not any(fnmatchcase(shown, p) for p in strings((flags["string"],))):
                    continue
                found += _list_plug(wiring(), node, node.attr(short), flags)
        return found or None
    patterns = strings((flags["string"],)) if "string" in flags else []
    categories = strings((flags["category"],)) if "category" in flags else []
    found = []
    for node, _ in nodes:
        added = set(node._added_names.values())
        # Maya lists an attribute that has an alias by it
        aliases = {target: alias for alias, target in node.aliases().items()}
        for shown, path in _listed(node):
            if flags.get("userDefined") and path.split(".")[0] not in added:
                continue
            leaf = shown.rpartition(".")[2]
            if patterns and not any(fnmatchcase(leaf, p) for p in patterns):
                continue
            attribute = node.attr(path)
            if flags.get("visible") and _details(attribute).hidden:
                continue
            if flags.get("settable") and not _details(attribute).settable:
                # A flag of the attribute, whatever locks or drives the plug
                continue
            if categories:
                # The categories the file gives, Maya's own are not known
                made = node._added(path.rpartition(".")[2])
                if made is None or not set(categories) & set(made.categories):
                    continue
            if flags.get("keyable") and not attribute.keyable:
                continue
            if flags.get("locked") or flags.get("unlocked"):
                state = attribute.locked
                if _is_proxy(attribute):
                    state = locked(wiring(), attribute)
                if flags.get("locked") and not state:
                    continue
                if flags.get("unlocked") and state:
                    continue
            if flags.get("channelBox") and not attribute.channel_box:
                continue
            if flags.get("scalar") and not _scalar(attribute):
                continue
            spec = attribute.spec
            if flags.get("hasData") and spec is not None and spec.kind == "message":
                continue
            alias = aliases.get(shown)
            if flags.get("shortNames"):
                # The multis the attribute is in, then its own name
                specs = node._specs()
                parts = path.split(".")
                kept = [part for part in parts[:-1] if specs[part].multi]
                shown = ".".join([*kept, parts[-1]])
            found.append(shown if alias is None else alias)
    return found or None


def _queried(node: Node, name: str) -> Attribute | None:
    """The attribute `attributeQuery` names, None when the node has none.
    Maya 2025 takes a name with its parents, each the parent of the next,
    Maya 2022 does not. Maya 2023 and 2024 were not measured and go by Maya
    2022."""
    if "[" in name:
        return None
    if not has_attribute(node, name):
        return None
    if "." in name:
        if maya_year(node.scene.version) < 2025:
            return None
        specs = node._specs()
        parent = None
        for part in name.split("."):
            short = short_attribute_name(node.type, part, node._added_names)
            if parent is not None and specs[short].parent != parent:
                return None
            parent = short
    return node.attr(name)


def _scene_number(attribute: Attribute, kind: str, number: float) -> float:
    """A number the specs or an `addAttr` give in centimetres, radians and
    seconds, in the scene's units."""
    if kind == "time":
        number *= TICKS_PER_SECOND
    # A double, also for an attribute of 32-bit floats
    return float(number) / attribute.node.scene.units.size(kind)


def default_values(attribute: Attribute) -> list[float] | None:
    """The default of a number, or of each child of a compound of numbers,
    in the scene's units."""
    spec = attribute.spec
    if spec is None:
        return None
    if spec.kind in NUMBER_KINDS:
        return [float(attribute._default(spec.short_name))]
    specs = attribute.node._specs()
    values = []
    for child in spec.children:
        child_spec = specs.get(child)
        if child_spec is None or child_spec.kind not in NUMBER_KINDS:
            raise RuntimeError(
                "Cannot return the default value of non-numeric attributes."
            )
        values.append(float(attribute._default(child)))
    return values or None


def _own_limits(attribute: Attribute) -> dict[str, float | None]:
    """The hard and soft limits of an attribute by `attributeQuery` flag.
    The hard limits of an enum of the node type are its first and last
    fields, an added one keeps those its `addAttr` gives."""
    spec = attribute.spec
    assert spec is not None  # the caller found the attribute by its spec
    added = attribute.node._added(spec.short_name)
    details = _details(attribute)
    if added is not None:
        hard = (added.minimum, added.maximum)
    elif details.enum_names is not None:
        fields = list(_enum_fields(details.enum_names))
        hard = (float(min(fields)), float(max(fields)))
    elif spec.fields:
        hard = (float(min(spec.fields)), float(max(spec.fields)))
    else:
        hard = (spec.minimum, spec.maximum)
    return {
        "minimum": hard[0],
        "maximum": hard[1],
        "softMin": details.soft_minimum,
        "softMax": details.soft_maximum,
    }


def _limits(attribute: Attribute) -> dict[str, list[float] | None]:
    """The limits `attributeQuery` gives, in the scene's units. A compound
    has a limit when every child has it, and gives the one of each child."""
    spec = attribute.spec
    assert spec is not None  # the caller found the attribute by its spec
    plugs = [attribute]
    if spec.children:
        plugs = [_child(attribute, name) for name in spec.children]
    found: dict[str, list[float] | None] = {}
    for plug in plugs:
        if plug.spec is None:
            return {}
        for flag, number in _own_limits(plug).items():
            numbers = found.setdefault(flag, [])
            if number is None or numbers is None:
                found[flag] = None
            else:
                numbers.append(_scene_number(plug, plug.spec.kind, number))
    return found


def _attribute_type(node: Node, spec: AttributeSpec, details: AttributeDetails) -> str:
    if details.type_name is not None:
        return details.type_name
    if spec.kind in NUMBER_KINDS or spec.children:
        return _TYPE_NAMES.get(spec.kind, spec.kind)
    if spec.kind == "message":
        return "message"
    if spec.kind == "other":
        raise NotImplementedError("the type of an attribute of an unknown kind")
    dumped = attribute_order(node.type, node.scene.version)
    if spec.kind in ("matrix", "fltMatrix") and spec.short_name not in dumped:
        # A matrix attribute or matrix data, which the kind does not tell
        if node._added(spec.short_name) is None:
            raise NotImplementedError("the type of a matrix of an unknown node type")
    return "typed"


_QUERY_FLAGS = (
    "node",
    "exists",
    "longName",
    "shortName",
    "attributeType",
    "multi",
    "keyable",
    "channelBox",
    "hidden",
    "storable",
    "readable",
    "writable",
    "connectable",
    "usedAsFilename",
    "enum",
    "numberOfChildren",
    "range",
    "softRange",
    "usedAsColor",
    "listParent",
    "listChildren",
    "listEnum",
    "listDefault",
    "minExists",
    "maxExists",
    "minimum",
    "maximum",
    "softMinExists",
    "softMaxExists",
    "softMin",
    "softMax",
    "indexMatters",
    "niceName",
    "categories",
)


def attribute_query(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("attributeQuery", flags, _QUERY_FLAGS)
    (name,) = strings(args)
    if "node" not in flags:
        raise NotImplementedError("attributeQuery without node")
    node, _ = names.one(flags["node"])
    attribute = _queried(node, name)
    if flags.get("exists"):
        return attribute is not None
    spec = None if attribute is None else attribute.spec
    if attribute is None or spec is None:
        raise RuntimeError("Attribute name not recognized.")
    added = node._added(spec.short_name)
    details = _details(attribute)
    if flags.get("longName"):
        return long_name(node, spec.short_name)
    if flags.get("shortName"):
        return spec.short_name
    if flags.get("attributeType"):
        return _attribute_type(node, spec, details)
    if flags.get("multi"):
        return spec.multi
    if flags.get("keyable"):
        return spec.keyable
    if flags.get("channelBox"):
        return spec.channel_box
    if flags.get("hidden"):
        return details.hidden
    if flags.get("storable"):
        return spec.storable
    if flags.get("readable"):
        return details.readable
    if flags.get("writable"):
        return details.writable
    if flags.get("connectable"):
        return details.connectable
    if flags.get("usedAsFilename"):
        if added is not None:
            return added.used_as_filename
        return spec.short_name in file_attribute_names(node.type)
    if flags.get("usedAsColor"):
        return details.used_as_color
    if flags.get("indexMatters"):
        return not details.indexless
    if flags.get("niceName") or flags.get("categories"):
        if added is None or (flags.get("niceName") and added.nice_name is None):
            # A name Maya makes from the long name, categories of its own
            raise NotImplementedError(
                "attributeQuery of a name or categories Maya gives"
            )
        return added.nice_name if flags.get("niceName") else list(added.categories)
    if flags.get("listParent"):
        if spec.parent is None:
            return None
        return [long_name(node, spec.parent)]
    if flags.get("listChildren"):
        children = [long_name(node, child) for child in spec.children]
        return children or None
    if flags.get("listEnum"):
        return None if details.enum_names is None else [details.enum_names]
    if flags.get("enum"):
        return _attribute_type(node, spec, details) == "enum"
    if flags.get("numberOfChildren"):
        return [len(spec.children)] if spec.children else None
    if flags.get("listDefault"):
        return default_values(attribute)
    limits = _limits(attribute)
    exists = {
        "minExists": "minimum",
        "maxExists": "maximum",
        "softMinExists": "softMin",
        "softMaxExists": "softMax",
    }
    for flag, limit in exists.items():
        if flags.get(flag):
            return limits.get(limit) is not None
    for flag, low, high in (
        ("range", "minimum", "maximum"),
        ("softRange", "softMin", "softMax"),
    ):
        if not flags.get(flag):
            continue
        lowest, highest = limits.get(low), limits.get(high)
        if lowest is None or highest is None:
            if flag == "softRange":
                raise NotImplementedError("attributeQuery softRange with no limits")
            raise RuntimeError(
                "Can only query -range for attributes with both a min and a max value."
            )
        return [*lowest, *highest]
    words = {"minimum": "min", "maximum": "max", "softMin": "soft min"}
    for flag in exists.values():
        if not flags.get(flag):
            continue
        if limits.get(flag) is not None:
            return limits[flag]
        if spec.kind not in NUMBER_KINDS and not spec.children:
            # Text and data have no limit to ask
            return None
        asked = words.get(flag, "soft max")
        short = asked.replace("soft m", "softM")
        raise RuntimeError(
            f"Can only query -{short} for attributes with a {asked} value."
        )
    raise NotImplementedError("attributeQuery with none of its handled flags")
