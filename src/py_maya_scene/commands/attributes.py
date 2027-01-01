"""Commands on attributes, `getAttr`, `listAttr` and `attributeQuery`."""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any, Callable

from ..attribute_paths import leaf_name, path_name
from ..binary import geometry as geo
from ..binary.scene_chunks import ARRAY_SIZES, Xform, float32_or_infinity
from ..data.node_types import PARENT_TYPES
from ..models.attribute import _overlap
from ..models.loading import placeholder
from ..models.reference_values import Driven
from ..resolvers.attribute_names import nice_added_name, nice_attribute_name
from ..resolvers.attribute_specs import INT_KINDS, NUMBER_KINDS
from ..resolvers.file_attributes import file_attribute_names, maya_year
from ..resolvers.type_details import (
    AttributeDetails,
    attribute_details,
    attribute_order,
    plugin_attributes,
)
from ..units import CONVERSION_TICKS, TICKS_PER_SECOND
from .connections import CONVERSIONS, Plug, instanced, plug_at
from .creators import created
from .flags import check_flags, one_string, strings
from .names import parses
from .nodes import (
    absent_attributes,
    check_plug,
    has_attribute,
    having,
    is_a,
    is_pattern,
    long_name,
    owner,
    per_instance,
    plug_owners,
    spread,
    unaliased,
)

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..resolvers.attribute_specs import AttributeSpec
    from ..storage.base import RecordFlags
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
_MATRIX_KINDS = frozenset(("matrix", "fltMatrix"))
# The plugs a chain of connections went through
Seen = frozenset


def _plug(names: Names, text: str) -> Attribute:
    """The attribute a command names as `node.attribute`."""
    node_name, _, attribute = text.partition(".")
    if not parses(node_name):
        raise TypeError(f"Object {text} is invalid")
    check_plug(text)
    node, path = owner(names, node_name, attribute)
    if attribute and not has_attribute(node, attribute):
        attribute = unaliased(node, attribute)
    if not attribute or not has_attribute(node, attribute):
        raise ValueError(f"No object matches name: {text}")
    short = node._short_name(attribute)
    found = node.attr(instanced(plug_at(node, path, short)))
    if found._unindexed_multi(len(found._path) - 1):
        # An attribute of the elements of a multi, with no element named
        raise ValueError(f"No object matches name: {text}")
    return found


def _drivers(wiring: Wiring, attribute: Attribute) -> list[tuple[Attribute, Plug]]:
    """The connections that drive the attribute, one of its parents or of
    its children, as the driven attribute and the plug driving it."""
    node = attribute.node

    def work() -> dict[str, list[tuple[Attribute, Plug]]]:
        by_root: dict[str, list[tuple[Attribute, Plug]]] = {}
        for _, source, destination in wiring.entries(node):
            if destination.node is not node:
                continue
            try:
                driven = node.attr(instanced(destination))
            except ValueError:  # a name no attribute can have
                continue
            by_root.setdefault(driven._path[0][0], []).append((driven, source))
        return by_root

    path = attribute._path
    given = wiring.once(node, "driven plugs", work).get(path[0][0], [])
    return [pair for pair in given if _overlap(path, pair[0]._path)]


def _converts(attribute: Attribute) -> bool:
    """Whether the plug is the output of a conversion node, which Maya puts
    between two plugs of different units."""
    return attribute.node.type in CONVERSIONS and attribute.name == "o"


def _conversion_numbers(wiring: Wiring, output: Attribute, seen: Seen) -> list[float]:
    """The numbers the output of a conversion node gives, one per child of
    its input, in the units connections pass."""
    node = output.node
    factor = float(node.attr("cf").value)
    given = node.attr("i")
    if not _drivers(wiring, given) and node.type == "unitConversion":
        # What its last source gave, which Maya leaves in it
        return [(_passed(wiring, given, seen) or 0.0) * factor]
    for driven, source in _drivers(wiring, given):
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


def _own(wiring: Wiring, attribute: Attribute, seen: Seen = frozenset()) -> Any:
    """The value of a plug nothing drives, the one the file stores, or the
    one Maya computes where the file tells it."""
    spec = attribute.spec
    node = attribute.node
    # What is worked out reads values through this module
    from .computed import worker

    work = worker(attribute, seen)
    if work is not None:
        return work(wiring, attribute)
    if wiring.time is not None and node.name == "time1" and attribute.name == "o":
        return float(wiring.time)
    if node.type == "choice" and attribute.name == "o":
        from .utilities import chosen

        return resolved(wiring, chosen(wiring, node), seen)
    if spec is not None and spec.short_name in _SHAPE_VALUES.get(node.type, ()):
        return _shape_value(wiring, node, spec.short_name)
    if spec is not None and spec.short_name == "jt" and node.type == "joint":
        # The axes a joint turns about, from one switch per axis
        free = []
        for axis in "xyz":
            if resolved(wiring, node.attr(f"jt{axis}")):
                free.append(axis)
        return "".join(free)
    if node.type.startswith("animCurve") and attribute.name == "i":
        # Nothing drives it, a curve over time reads the current time and
        # no file keeps the last input of the others
        timed = node.type.startswith("animCurveT")
        last = wiring.held.get(attribute)
        if last is not None and not (timed and wiring.time is not None):
            return last
        if not timed:
            return 0.0
        time = wiring.names.one("time1")[0].attr("o")
        if wiring.time is None and time._exact_records():
            return time.value
    if spec is not None and _KEPT_IDS.get(node.type) == spec.short_name:
        index = attribute._path[-1][1]
        stored = node.attr(spec.short_name)._element_indices()
        if index is not None and index[0] not in stored:
            return attribute._default(spec.short_name)
    if spec is not None and not spec.storable and attribute._is_numeric():
        if node._added(spec.short_name) is not None:
            # No node computes an attribute a file added, it keeps its default
            return attribute._default(spec.short_name)
    if spec is not None and spec.short_name in ("ipt", "ict"):
        given = f"{path_name(attribute._path[:-1])}.igt"
        if node.type == "blendShape" and wiring.into(node.attr(given)) is not None:
            # How far the target shape is from the one it deforms
            from .geometry import target_kept

            kept = target_kept(wiring, node.attr(given))
            if spec.short_name == "ipt":
                return kept.moves
            # Maya gives no names while a mesh is the target
            named = kept.components
            return None if named[:1] and named[0].startswith("vtx") else named
    held = _held_list(wiring, attribute)
    if held is not None and attribute._path[1][1] is not None:
        return _held_element(attribute, *held)
    return attribute.value


def _held_element(attribute: Attribute, numbers: list[float], width: int) -> Any:
    """One of the colours or UVs of a set, or a number of it, 0 for those the
    set does not hold."""
    (_, index), *child = attribute._path[1:]
    assert index is not None  # told by the caller
    found = numbers[index[0] * width : (index[0] + 1) * width] or [0.0] * width
    found = [float32_or_infinity(number) for number in found]
    if not child:
        return tuple(found)
    spec = attribute.node._specs()[attribute._path[1][0]]
    return found[spec.children.index(child[0][0])]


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
        if number is None and node.type == "reference":
            # A placeholder the file gives no value
            return 0.0
        if not isinstance(number, float):
            raise NotImplementedError(f"{attribute} is not one number")
        return number
    value = resolved(wiring, attribute, seen)
    if spec is None or spec.kind not in NUMBER_KINDS or isinstance(value, list):
        raise NotImplementedError(f"{attribute} is not one number")
    return float(value) * node.scene.units.size(spec.kind)


def three(wiring: Wiring, node: Node, name: str) -> list[float]:
    """The numbers of a compound of three, in the units connections pass."""
    compound = node.attr(name)
    assert compound.spec is not None
    kind = node._specs()[compound.spec.children[0]].kind
    size = node.scene.units.size(kind)
    return [float(number) * size for number in resolved(wiring, compound)]


def _alike(attribute: Attribute, driver: Attribute) -> bool:
    """Whether two plugs hold numbers of the same units."""
    spec, other = attribute.spec, driver.spec
    if spec is None or other is None or spec.kind != other.kind:
        return False
    if not spec.children or attribute._is_array():
        return True
    for name, source in zip(spec.children, other.children):
        if not _alike(_child(attribute, name), _child(driver, source)):
            return False
    return True


def _stands_in(attribute: Attribute) -> bool:
    """Whether a plug is a placeholder of a reference node."""
    return (
        attribute.node.type == "reference" and placeholder(attribute.name) is not None
    )


def _held_out(
    wiring: Wiring, attribute: Attribute, driver: Attribute, seen: Seen
) -> Any:
    """What the placeholder of a reference that is not loaded gives a plug,
    centimetres, radians and seconds of the type of the plug it stands for."""
    records = driver._exact_records()
    if _drivers(wiring, driver) or not records:
        given: Any = _passed(wiring, driver, seen) or 0.0
    elif records[-1].type == "STR":
        given = records[-1].get_value()
    else:
        given = records[-1].data()
        if given is None:
            numbers = records[-1].numbers([None])
            if numbers is None:
                raise NotImplementedError(
                    f"{driver} holds data that is not decoded yet"
                )
            given = numbers[0][0] if len(numbers[0]) == 1 else tuple(numbers[0])
    spec = attribute.spec
    if spec is None or (spec.kind == "string") != isinstance(given, str):
        raise NotImplementedError(f"{driver} drives {attribute}, of another kind")
    if isinstance(given, str):
        return given
    if spec.kind in ("matrix", "fltMatrix"):
        if isinstance(given, (list, tuple)):
            return list(given)
        if given == 0.0:
            # What a file saved with the reference loaded holds
            return given
    if spec.kind in NUMBER_KINDS and isinstance(given, float):
        if spec.kind == "time":
            given *= TICKS_PER_SECOND
        return attribute._convert(given, spec.kind, True)
    # One zero gives each child zero, as a file saved with the reference
    # loaded holds
    parts: tuple[float, ...] = (0.0,) * len(spec.children)
    if isinstance(given, tuple):
        parts = tuple(float(number) for number in given)
    elif given != 0.0:
        parts = ()
    if not spec.children or len(parts) != len(spec.children):
        raise NotImplementedError(f"{driver} drives {attribute}, of another kind")
    values = []
    for name, number in zip(spec.children, parts):
        child = _child(attribute, name)
        kind = child.spec.kind if child.spec is not None else None
        values.append(child._convert(number, kind, True))
    return tuple(values)


def _given(wiring: Wiring, attribute: Attribute, driver: Attribute, seen: Seen) -> Any:
    """The value a plug gets from the plug connected to it."""
    if driver.node.type == "choice" and driver.name == "o":
        from .utilities import chosen

        picked = chosen(wiring, driver.node)
        found = wiring.into(picked)
        if found is None:
            raise NotImplementedError(f"{driver} drives {attribute}, nothing chosen")
        source = found[1]
        given = source.node.attr(instanced(source))
        return _given(wiring, attribute, given, _visited(driver, seen))
    spec = attribute.spec
    other = driver.spec
    if _stands_in(driver):
        return _held_out(wiring, attribute, driver, seen)
    from .computed import worker

    told = _converts(driver) or worker(driver, seen) is not None
    if other is None or not (other.storable or told):
        raise NotImplementedError(f"{driver} drives {attribute}, Maya computes it")
    if not _converts(driver) and _alike(attribute, driver):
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
        # Compounds of other numbers, `double3` into `float3` or a distance
        values = []
        for name, source in zip(spec.children, other.children):
            child = _child(attribute, name)
            values.append(_given(wiring, child, _child(driver, source), seen))
        return tuple(values)
    if spec is not None and spec.kind in _MATRIX_KINDS and other.kind in _MATRIX_KINDS:
        numbers = resolved(wiring, driver, seen)
        if spec.kind == "fltMatrix" and numbers is not None:
            return [float32_or_infinity(number) for number in numbers]
        return numbers
    number = internal(wiring, driver, seen)
    if spec is None:
        # A plug of no unit takes the number as it comes
        return number
    if spec.kind in NUMBER_KINDS:
        return attribute._convert(number, spec.kind, True)
    raise NotImplementedError(f"{driver} drives {attribute}, of another kind")


def holds(wiring: Wiring, source: Plug) -> bool:
    """Whether a plug driven by `source` takes the value `setAttr` gives it
    and shows it until Maya computes it again."""
    node = source.node
    if node.type in CONVERSIONS:
        given = wiring.driver(node, "i", "input")
        return given is not None and holds(wiring, given)
    if is_a(node, "animCurve") or node.type == "blendWeighted":
        return True
    name = leaf_name(source.attribute)
    if node.type == "pairBlend":
        return name[:2] in ("ot", "or")
    if node.type.startswith("animBlendNode"):
        return name[:1] == "o"
    return is_a(node, "constraint") and name[:2] in ("ct", "cr", "cs")


def driven(wiring: Wiring, attribute: Attribute) -> Driven:
    """What a plug that something drives shows, for the edits of a reference."""
    takes = all(holds(wiring, source) for _, source in _drivers(wiring, attribute))
    try:
        value = resolved(wiring, attribute)
    except NotImplementedError:
        value = None
    return Driven(takes, value, takes and wiring.held.get(attribute) is not None)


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
        # The lower limit wins over a limit below it
        if node.attr(f"x{short}e").value:
            number = min(number, node.attr(f"x{short}l").value)
        if node.attr(f"m{short}e").value:
            number = max(number, node.attr(f"m{short}l").value)
        kept.append(number)
    if several:
        return type(value)(kept)
    return kept[0]


def value_of(wiring: Wiring, node: Node, name: str) -> Any:
    """What a plug of a node holds, or what drives it gives."""
    return resolved(wiring, node.attr(name))


def resolved(wiring: Wiring, attribute: Attribute, seen: Seen = frozenset()) -> Any:
    """The value of a plug as `Attribute.value` gives it, read from the plug
    that drives it when a connection does."""
    seen = _visited(attribute, seen)
    path = attribute._path
    drivers = _drivers(wiring, attribute)
    if not drivers:
        return _own(wiring, attribute, seen)
    if wiring.time is None:
        held = wiring.held.get(attribute)
        if held is not None:
            return within_limits(attribute, held)
        if wiring.held.among(attribute):
            return _by_child(wiring, attribute, seen)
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
        if len(driven._path) < len(path) and (_converts(driver) or _stands_in(driver)):
            # A child of a compound driven by one plug with no children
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
    return _by_child(wiring, attribute, seen)


def _by_child(wiring: Wiring, attribute: Attribute, seen: Seen) -> tuple[Any, ...]:
    """The value of a compound, from what each of its children shows."""
    assert attribute.spec is not None  # it has children
    values = []
    for child in attribute.spec.children:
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
        number = attribute._stored_numbers(attribute.node._record.internal_units)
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
    held = _held_list(wiring, attribute)
    if held is not None and attribute._path[1][1] is None:
        return list(range(len(held[0]) // held[1]))
    node = attribute.node
    stored = attribute._element_indices()
    if stored and attribute._in_internal_multi() and attribute._sparse() is None:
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
    takes them, as `low:mid=5:high`. Maya passes over empty names, and keeps
    the first name a value is given."""
    fields: dict[int, str] = {}
    value = 0
    for part in names.split(":"):
        if not part:
            continue
        name, equals, number = part.partition("=")
        if equals:
            if not number.lstrip("-").isdigit():
                raise NotImplementedError(f"the enum name {part}")
            value = int(number)
        fields.setdefault(value, name)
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


# Kinds of value `getAttr` was seen to give for several plugs
_SEVERAL = (
    "doubleLinear",
    "doubleAngle",
    "double",
    "double3",
    "float",
    "float2",
    "float3",
    "long",
    "short",
    "enum",
    "bool",
    "string",
    "matrix",
    "mesh",
)
_ELEMENTS = re.compile(r"\[(?:\*|(\d+):(\d+))\]")
_NOT_RETRIEVED = "The value for the attribute could not be retrieved."
_ONE_ASKED = "Cannot evaluate more than one attribute."


def _get_several(
    wiring: Wiring, words: list[str], flags: dict[str, Any]
) -> list[Any] | None:
    """What `getAttr` gives of an attribute several nodes have, one after
    the other. Maya refuses plugs of different attributes and those of an
    attribute the file adds."""
    plugs = [_plug(wiring.names, word) for word in words]
    if flags.get("multiIndices"):
        return None
    first = plugs[0]
    for plug in plugs:
        spec = plug.spec
        if plug._path != first._path or spec is None:
            raise RuntimeError(_ONE_ASKED)
        if plug.node._added(plug._path[0][0]):
            raise RuntimeError(_ONE_ASKED)
        if plug.node.type != first.node.type:
            if not (plug.node.is_transform and first.node.is_transform):
                raise NotImplementedError(f"getAttr of {words[0]} and {words[1]}")
    kind = _type_name(first)
    if kind == "TdataCompound" and flags:
        if flags.get("type"):
            raise RuntimeError(_NOT_RETRIEVED)
    elif kind not in _SEVERAL:
        raise NotImplementedError(f"getAttr of several {kind}")
    if kind == "mesh" and not flags:
        return None
    return _get_each(wiring, words, flags)


def _get_each(wiring: Wiring, words: list[str], flags: dict[str, Any]) -> list[Any]:
    found = []
    for word in words:
        value = get_attr(wiring, (word,), flags)
        if isinstance(value, list):
            found += value
        else:
            found.append(value)
    return found


def elements_named(wiring: Wiring, name: str) -> list[str] | None:
    """The elements a plug name with `[*]` or a range names, None for a name
    with neither. A range names elements the multi does not have too."""
    node_name, _, rest = name.partition(".")
    asked = _ELEMENTS.search(rest)
    if asked is None:
        return None
    before, after = rest[: asked.start()], rest[asked.end() :]
    if _ELEMENTS.search(after) is not None:
        raise NotImplementedError(f"getAttr of {name}, elements of elements")
    try:
        multi = _plug(wiring.names, f"{node_name}.{before}")
    except ValueError:
        raise ValueError(f"No object matches name: {name}") from None
    indices = []
    each = per_instance(multi.node, multi._path[-1][0])
    if multi._is_array() or each:
        first, last = asked.groups()
        if first is None:
            indices = _indices(wiring, multi) if multi._is_array() else []
            if each and not indices:
                indices = list(range(len(multi.node.paths)))
        else:
            indices = list(range(int(first), int(last) + 1))
    if not indices:
        raise ValueError(f"No object matches name: {name}")
    return [f"{node_name}.{before}[{index}]{after}" for index in indices]


def get_attr(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("getAttr", flags, _GET_FLAGS)
    words = strings(spread(wiring.names, args))
    if not words:
        raise TypeError("Not enough objects for this command (expected at least 1).")
    # Maya passes over the nodes named among plugs
    plugs = [w for w in words if "." in w or not wiring.names.find(w)]
    if not plugs:
        raise RuntimeError("No attribute was specified.")
    if len(plugs) > 1:
        return _get_several(wiring, plugs, flags)
    (name,) = plugs
    if is_pattern(name.partition(".")[0]):
        raise ValueError(f"No object matches name: {name}")
    elements = elements_named(wiring, name)
    if elements is not None and len(elements) == 1:
        return get_attr(wiring, (elements[0],), flags)
    if elements is not None:
        if flags.get("multiIndices"):
            return None
        return _get_each(wiring, elements, flags)
    node_name, _, attribute_name = name.partition(".")
    several = having(wiring.names, node_name, attribute_name)
    if len(several) > 1:
        # The last node first, as Maya takes a pattern
        words = [f"{path}.{attribute_name}" for _, path in reversed(several)]
        return _get_several(wiring, words, flags)
    attribute = _plug(wiring.names, name)
    spec = attribute.spec
    if flags.get("time") is not None:
        # The value at that time, plugs no curve drives keep theirs
        wiring.time = float(flags["time"])
        try:
            return get_attr(
                wiring, (name,), {k: v for k, v in flags.items() if k != "time"}
            )
        finally:
            wiring.time = None
    if flags.get("type"):
        return _type_name(attribute)
    if flags.get("size"):
        return len(_indices(wiring, attribute)) if attribute._is_array() else 1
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
        return settable(wiring, attribute)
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
    shown = _shown(wiring, attribute)
    if wiring.time is None:
        _remember(wiring, attribute)
    return shown


def _remember(wiring: Wiring, attribute: Attribute) -> None:
    """Keep what curves over time gave the plugs read."""
    plugs = [attribute]
    if attribute.spec is not None:
        plugs += [attribute.node.attr(name) for name in attribute.spec.children]
    for plug in plugs:
        found = wiring.into(plug)
        if found is not None and found[1].node.type.startswith("animCurveT"):
            wiring.held.read(plug, resolved(wiring, plug))


# The colours and the UVs of a set of a mesh, by short names
_SET_LISTS = (["clst", "clsp"], ["uvst", "uvsp"])


# What a curve or a surface shape tells of its geometry, by short name
_SHAPE_VALUES = {
    "nurbsCurve": ("d", "s", "f", "min", "max", "mmv"),
    "nurbsSurface": (
        *("d", "du", "dv", "sp", "su", "sv", "fu", "fv"),
        *("mmu", "mnu", "mxu", "mmv", "mnv", "mxv"),
    ),
}


def _shape_value(wiring: Wiring, node: Node, name: str) -> Any:
    """The degrees, spans, forms and ranges of the curve or surface of a
    shape."""
    # Shapes are worked out with the values this module reads
    from .geometry import stored

    found = stored(wiring, node)
    values: dict[str, Any] = {}
    if isinstance(found, geo.NurbsCurve):
        low, high = _reach(found.knots, found.degree)
        values = {"d": found.degree, "s": found.spans, "f": found.form}
        values.update({"min": low, "max": high, "mmv": (low, high)})
    elif isinstance(found, geo.NurbsSurface):
        values = {"du": found.degree_u, "dv": found.degree_v}
        values.update({"su": found.spans_u, "sv": found.spans_v})
        values.update({"fu": found.form_u, "fv": found.form_v})
        values["mnu"], values["mxu"] = _reach(found.knots_u, found.degree_u)
        values["mnv"], values["mxv"] = _reach(found.knots_v, found.degree_v)
        values["d"] = (found.degree_u, found.degree_v)
        values["sp"] = (found.spans_u, found.spans_v)
        values["mmu"] = (values["mnu"], values["mxu"])
        values["mmv"] = (values["mnv"], values["mxv"])
    return values[name]


def _reach(knots: list[float], degree: int) -> tuple[float, float]:
    """The first and the last parameter of a curve."""
    return knots[degree - 1], knots[len(knots) - degree]


def _held_list(wiring: Wiring, attribute: Attribute) -> tuple[list[float], int] | None:
    """The colours or the UVs a set of a mesh holds, which a `.mb` keeps in the
    mesh's own record, and how many numbers each takes. None for another plug
    and for a mesh Maya has not computed yet, one its creator alone makes, or
    nodes that are no deformers for all those of a set."""
    node = attribute.node
    path = attribute._path
    if node.type != "mesh" or [name for name, _ in path[:2]] not in _SET_LISTS:
        return None
    multi, element = path[0]
    if element is None or element[0] != element[1]:
        return None
    drivers = _drivers(wiring, node.attr("i"))
    if not drivers:
        mesh = wiring.kept(node, "record geometry", node._record.geometry)
    elif created(wiring, drivers[0][1].node) is not None:
        return None
    else:
        from .geometry import history, shaped

        if path[1][1] is None:
            made = history(wiring, node)
            if made is None or made.original is None:
                return None
        mesh = shaped(wiring, node)
    if not isinstance(mesh, geo.Mesh):
        return None
    leaf = "clsn" if multi == "clst" else "uvsn"
    name = node.attr(f"{multi}[{element[0]}].{leaf}").value
    if multi == "clst":
        for kept in mesh.colour_sets:
            if kept[0] == name:
                return kept[2], 4
        return [], 4
    for held in mesh.uv_sets:
        if held[0] == name:
            return held[1], 2
    return [], 2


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


def settable(wiring: Wiring, attribute: Attribute) -> bool:
    """Whether `setAttr` takes a value for the plug. A plug that holds one
    stays settable."""
    for _, source in _drivers(wiring, attribute):
        if not holds(wiring, source):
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
    "array",
    "scalarAndArray",
    "connectable",
    "read",
    "write",
)
# The filters of `listAttr` that hold for a plug and what is under it too
_PLUG_FILTERS = frozenset(
    "keyable scalar array scalarAndArray connectable read write settable "
    "locked unlocked channelBox visible hasData userDefined string".split()
)
# Kinds of added data `listAttr -array` lists
_ARRAY_KINDS = frozenset(("doubleArray", "vectorArray"))


def _scalar(attribute: Attribute) -> bool:
    """Whether the attribute holds one number, which `listAttr -scalar`
    lists. Maya counts its addresses as numbers."""
    spec = attribute.spec
    if spec is None or spec.children:
        return False
    if spec.kind == "other":
        return _details(attribute).type_name == "addr"
    return spec.kind in NUMBER_KINDS


def _flags_of_elements(attribute: Attribute) -> list[RecordFlags]:
    """The flags an attribute under a multi with no index has in the elements
    the file gives them for."""
    path = attribute._path
    specs = attribute.node._specs()
    if not any(index is None and specs[name].multi for name, index in path[:-1]):
        return []
    names = [name for name, _ in path]
    found = []
    for _, place in attribute._records():
        if [name for name, _ in place] == names:
            found.append(attribute.node.attr(path_name(place))._current_flags())
    return found


def _passes(
    attribute: Attribute, flags: dict[str, Any], wiring: Callable[[], Wiring]
) -> bool:
    """Whether the filters of `listAttr` keep an attribute."""
    node = attribute.node
    if flags.get("userDefined"):
        if node._added(attribute._path[0][0]) is None:
            return False
    if "string" in flags:
        leaf = attribute._path[-1][0]
        if not flags.get("shortNames"):
            leaf = long_name(node, leaf)
        if not any(fnmatchcase(leaf, p) for p in strings((flags["string"],))):
            return False
    details = _details(attribute)
    if flags.get("visible") and details.hidden:
        return False
    # Flags of the attribute, whatever locks or drives the plug
    if flags.get("settable") and not details.settable:
        return False
    if flags.get("connectable") and not details.connectable:
        return False
    if flags.get("read") and not details.readable:
        return False
    if flags.get("write") and not details.writable:
        return False
    elements = _flags_of_elements(attribute)
    if flags.get("keyable") and not attribute.keyable:
        if not any(element.keyable for element in elements):
            return False
    if bool(flags.get("locked")) != bool(flags.get("unlocked")):
        state = attribute.locked or any(element.locked for element in elements)
        if _is_proxy(attribute):
            state = locked(wiring(), attribute)
        if flags.get("locked") and not state:
            return False
        if flags.get("unlocked") and state:
            return False
    if flags.get("channelBox") and not attribute.channel_box:
        if not any(element.channel_box for element in elements):
            return False
    spec = attribute.spec
    numbers = flags.get("scalar") or flags.get("scalarAndArray")
    arrays = flags.get("array") or flags.get("scalarAndArray")
    if numbers or arrays:
        is_array = details.array or (spec is not None and spec.kind in _ARRAY_KINDS)
        if not (numbers and _scalar(attribute) or arrays and is_array):
            return False
    if flags.get("hasData") and spec is not None and spec.kind == "message":
        return False
    return True


def _under(node: Node) -> dict[str, list[str]]:
    """The attributes under each attribute of a node in Maya's order, by
    short names, the attributes with no parent under an empty name."""
    specs = node._specs()
    found: dict[str, list[str]] = {}
    for _, path in _listed(node):
        short = path.rpartition(".")[2]
        found.setdefault(specs[short].parent or "", []).append(short)
    return found


def _aliased(node: Node) -> dict[str, str]:
    """The alias of each plug of a node that has one."""
    return {target: alias for alias, target in node.aliases().items()}


def _lists(
    node: Node,
    under: dict[str, list[str]],
    short: str,
    flags: dict[str, Any],
    wiring: Callable[[], Wiring],
    whole: bool = False,
) -> bool:
    """Whether the filters of `listAttr` keep an attribute or one under it,
    unless `whole` only a multi whose elements the file does not tell and
    those under it."""
    spec = node._specs()[short]
    made = spec.internal or (per_instance(node, short) and not spec.storable)
    whole = whole or (spec.multi and made)
    if whole and _passes(node.attr(short), flags, wiring):
        return True
    for child in under.get(short, []):
        if _lists(node, under, child, flags, wiring, whole):
            return True
    return False


def _list_plug(
    wiring: Wiring,
    start: Attribute,
    under: dict[str, list[str]],
    aliases: dict[str, str],
    flags: dict[str, Any],
) -> list[str]:
    """`listAttr` of a plug, the attribute then those under it. With
    `multi` a multi gives its elements, those the file sets or connects,
    each by its alias when it has one. A name is the multis the attribute
    is in, then its own. `under` is what `_under` gives of its node and
    `aliases` the alias of each plug that has one."""
    node = start.node
    specs = node._specs()
    short_names = bool(flags.get("shortNames"))
    listed: list[str] = []

    def label(short: str) -> str:
        return short if short_names else long_name(node, short)

    def element(path: str, shown: list[str], whole: list[str], short: str) -> None:
        if _passes(node.attr(path), flags, lambda: wiring):
            listed.append(aliases.get(".".join(whole), ".".join(shown)))
        if not specs[short].multi:
            shown, whole = shown[:-1], whole[:-1]
        for child in under.get(short, []):
            walk(f"{path}.{child}", shown, whole, child)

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
        if specs[short].multi:
            whole.append(long_name(node, short) + suffix)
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
        if set(flags) - {"multi", "shortNames"} - _PLUG_FILTERS:
            raise NotImplementedError(f"listAttr of a plug with {sorted(flags)}")
        found = []
        for word in words:
            if "." not in word:
                raise NotImplementedError("listAttr of plugs and nodes")
            # Every element, as with no index
            plain = word.replace("[*]", "")
            owners, parts = plug_owners(names, plain)
            if parts and not has_attribute(owners[0][0], plain.partition(".")[2]):
                raise NotImplementedError(f"listAttr of the component {word}")
            start = _plug(names, plain)
            node = start.node
            found += _list_plug(wiring(), start, _under(node), _aliased(node), flags)
        return found or None
    nodes = []
    for name in words:
        nodes += names.pick(name)
    if flags.get("multi"):
        handled = ("multi", "shortNames", *_PLUG_FILTERS)
        check_flags("listAttr -multi", flags, handled)
        found = []
        for node, _ in nodes:
            under = _under(node)
            aliases = _aliased(node)
            for short in under.get("", []):
                if not _lists(node, under, short, flags, wiring, True):
                    continue
                if "string" not in flags:
                    if _lists(node, under, short, flags, wiring):
                        # Maya lists those its session made, no file tells them
                        raise NotImplementedError(
                            f"listAttr multi of {node.name}, with {short}"
                        )
                found += _list_plug(wiring(), node.attr(short), under, aliases, flags)
        return found or None
    categories = strings((flags["category"],)) if "category" in flags else []
    found = []
    for node, _ in nodes:
        # Maya lists an attribute that has an alias by it
        aliases = _aliased(node)
        for shown, path in _listed(node):
            attribute = node.attr(path)
            if categories:
                # The categories the file gives, Maya's own are not known
                made = node._added(path.rpartition(".")[2])
                if made is None or not set(categories) & set(made.categories):
                    continue
            if not _passes(attribute, flags, wiring):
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
            short = node._short_name(part)
            if specs[short].parent != parent:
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
        added = plug.node._added(plug.spec.short_name) is not None
        for flag, number in _own_limits(plug).items():
            numbers = found.setdefault(flag, [])
            if number is None or numbers is None:
                found[flag] = None
            elif plug.spec.kind == "time" and added:
                # As `addAttr` was given it, in any unit
                numbers.append(number)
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


# `attributeQuery` flags of one relation, one name and one value. Of several
# names Maya gives the first of these
_QUERY_LISTS = ("listParent", "listChildren", "listSiblings")
_QUERY_NAMES = ("shortName", "longName", "niceName", "attributeType", "categories")
_QUERY_LIMITS = {
    "minimum": ("min", "min value"),
    "maximum": ("max", "max value"),
    "softMin": ("softMin", "soft min value"),
    "softMax": ("softMax", "soft max value"),
    "range": ("range", "both a min and a max value"),
    "softRange": ("softRange", "both a soft min and a soft max value"),
}
_QUERY_VALUES = (*_QUERY_LIMITS, "listEnum", "listDefault", "numberOfChildren")
# The limits each flag asks the existence of
_QUERY_EXIST = {
    "minExists": ("minimum",),
    "maxExists": ("maximum",),
    "rangeExists": ("minimum", "maximum"),
    "softMinExists": ("softMin",),
    "softMaxExists": ("softMax",),
    "softRangeExists": ("softMin", "softMax"),
}
_QUERY_STATES = (
    "exists",
    "multi",
    "keyable",
    "channelBox",
    "hidden",
    "storable",
    "readable",
    "writable",
    "connectable",
    "usedAsFilename",
    "usedAsColor",
    "enum",
    "message",
    "indexMatters",
    "internal",
    "internalGet",
    "internalSet",
    "cachedInternally",
)
_QUERY_WHERE = ("node", "type", "typeExact")


def _node_asked(names: Names, flags: dict[str, Any]) -> tuple[Node, bool]:
    """The node `attributeQuery` asks of, or a node of the type it names,
    and whether it asks of the type."""
    node = None
    if "node" in flags:
        word = str(flags["node"])
        if is_pattern(word):
            raise NotImplementedError(f"attributeQuery of the nodes of {word}")
        found = []
        if word:
            try:
                found = plug_owners(names, word)[0]
            except ValueError:
                pass
        if len(found) != 1:
            reason = "More than one object matches" if found else "No object matches"
            raise TypeError(f"{reason} name: {word}")
        node = found[0][0]
    asked = flags.get("type", flags.get("typeExact"))
    if asked is None:
        if node is None:
            raise RuntimeError("No nodes or node types specified.")
        return node, False
    if asked not in PARENT_TYPES:
        raise RuntimeError("Unable to find specified node type.")
    return names.scene._type_node(asked), True


def attribute_query(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    known = (*_QUERY_LISTS, *_QUERY_NAMES, *_QUERY_VALUES, *_QUERY_EXIST)
    check_flags("attributeQuery", flags, (*known, *_QUERY_STATES, *_QUERY_WHERE))
    name = one_string(args)
    asked = [flag for flag in flags if flag not in _QUERY_WHERE]
    lists = [flag for flag in _QUERY_LISTS if flag in asked]
    values = [flag for flag in _QUERY_VALUES if flag in asked]
    states = [flag for flag in _QUERY_STATES if flag in asked]
    if not asked:
        raise RuntimeError("No information was requested.")
    if len(values) > 1 or (values and (lists or states)):
        raise RuntimeError("Only boolean flags can be combined.")
    if len(lists) > 1:
        raise RuntimeError("ls|lc|lp flags cannot be combined.")
    node, of_type = _node_asked(names, flags)
    if not has_attribute(node, name):
        name = unaliased(node, name)
    attribute = _queried(node, name)
    spec = None if attribute is None else attribute.spec
    if attribute is None or spec is None:
        if "exists" in asked:
            return False
        raise RuntimeError("Attribute name not recognized.")
    if of_type and node._added(spec.short_name) is not None:
        return False
    if lists:
        return _related(node, spec, lists[0])
    if "listEnum" in asked:
        enum_names = _details(attribute).enum_names
        return None if enum_names is None else [enum_names]
    if "numberOfChildren" in asked:
        return [len(spec.children)] if spec.children else None
    for flag in _QUERY_NAMES:
        if flag in asked:
            return _named(attribute, spec, flag)
    if "listDefault" in asked:
        return default_values(attribute)
    limits = _limits(attribute)
    if values:
        return _limit_asked(limits, spec, values[0])
    # Every state asked has to hold
    held = True
    for flag in states:
        held = _state(attribute, spec, flag) and held
    for flag, needed in _QUERY_EXIST.items():
        if flag in asked:
            held = held and all(limits.get(limit) is not None for limit in needed)
    return held


def _related(node: Node, spec: AttributeSpec, flag: str) -> list[str] | None:
    """The parent, the children or the siblings of an attribute."""
    if flag == "listChildren":
        children = spec.children
    elif spec.parent is None:
        return None
    elif flag == "listParent":
        children = (spec.parent,)
    else:
        siblings = node._specs()[spec.parent].children
        children = tuple(name for name in siblings if name != spec.short_name)
    return [long_name(node, child) for child in children] or None


def _named(attribute: Attribute, spec: AttributeSpec, flag: str) -> Any:
    """A name, the type or the categories of an attribute."""
    node = attribute.node
    added = node._added(spec.short_name)
    if flag == "shortName":
        return spec.short_name
    long = long_name(node, spec.short_name)
    if flag == "longName":
        return long
    if flag == "attributeType":
        return _attribute_type(node, spec, _details(attribute))
    if flag == "niceName":
        if added is None:
            return nice_attribute_name(node.type, long)
        return added.nice_name or nice_added_name(long)
    if added is not None:
        return list(added.categories)
    if spec.short_name in plugin_attributes(node.type, node.scene.version):
        raise NotImplementedError("attributeQuery of categories a plugin gives")
    return []


def _state(attribute: Attribute, spec: AttributeSpec, flag: str) -> bool:
    """What a flag of `attributeQuery` that answers yes or no tells."""
    node = attribute.node
    added = node._added(spec.short_name)
    details = _details(attribute)
    if flag == "usedAsFilename":
        if added is not None:
            return added.used_as_filename
        return spec.short_name in file_attribute_names(node.type)
    if flag == "enum":
        return _attribute_type(node, spec, details) == "enum"
    if flag == "cachedInternally" or (flag.startswith("internal") and spec.internal):
        raise NotImplementedError(f"attributeQuery {flag} of {attribute.name}")
    states = {
        "exists": True,
        "multi": spec.multi,
        "keyable": spec.keyable,
        "channelBox": spec.channel_box,
        "hidden": details.hidden,
        "storable": spec.storable,
        "readable": details.readable,
        "writable": details.writable,
        "connectable": details.connectable,
        "usedAsColor": details.used_as_color,
        "message": spec.kind == "message",
        "indexMatters": not details.indexless,
    }
    return states.get(flag, False)


def _limit_asked(
    limits: dict[str, list[float] | None], spec: AttributeSpec, flag: str
) -> list[float] | None:
    """A limit or both of a range."""
    if flag in ("range", "softRange"):
        low, high = (
            ("minimum", "maximum") if flag == "range" else ("softMin", "softMax")
        )
        lowest, highest = limits.get(low), limits.get(high)
        if lowest is not None and highest is not None:
            return [*lowest, *highest]
    elif limits.get(flag) is not None:
        return limits[flag]
    elif spec.kind not in NUMBER_KINDS and not spec.children:
        # Text and data have no limit to ask
        return None
    short, needed = _QUERY_LIMITS[flag]
    what = needed if needed.startswith("both") else f"a {needed}"
    raise RuntimeError(f"Can only query -{short} for attributes with {what}.")
