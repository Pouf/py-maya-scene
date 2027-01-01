"""Commands that edit what a file holds, `setAttr`, `rename`, `lockNode`,
`fileInfo`, `connectAttr`, `disconnectAttr`, `addAttr` and `deleteAttr`."""

from __future__ import annotations

import logging
import math
import re
import sys
from typing import TYPE_CHECKING, Any, Callable, Sequence

from ..attribute_paths import index_text, path_name
from ..binary import scene_chunks as sc
from ..binary.scene_chunks import ARRAY_SIZES, COMPOUND, float32_or_infinity
from ..convert.common import TAG_TYPES
from ..data.command_flags import COMMAND_FLAGS
from ..mel import number_literal, quote
from ..models.name_index import joined
from ..models.reference_saving import Given, placeholder_value, write_placeholder
from ..models.rename import _check_free
from ..resolvers.attribute_specs import INT_KINDS, NUMBER_KINDS
from ..resolvers.default_nodes import STARTUP_NODES
from ..resolvers.file_attributes import maya_year
from ..storage.ma import (
    AT_CODES,
    AT_NAMES,
    DT_NAMES,
    DT_TAGS,
    AddAttr,
    attr_from_addattr,
)
from ..units import TICKS_PER_SECOND, round_half_away, scene_value
from .attributes import (
    _ANY_KINDS,
    _child,
    _details,
    _drivers,
    _enum_fields,
    _limits,
    _own_limits,
    _passed,
    _plug,
    default_values,
    elements_named,
    get_attr,
    holds,
    internal,
    locked,
    locked_above,
    locked_around,
    mirrored,
    resolved,
    settable,
    stands_for,
    within_limits,
)
from .connections import CONVERSIONS, Plug, instanced, plug_at
from .creators import Created
from .flags import COMMAND_ERROR, check_flags, no_more, several, strings
from .names import in_namespace
from .nodes import (
    check_plug,
    first_of,
    has_attribute,
    having,
    indexed,
    is_a,
    is_startup,
    lockable,
    long_name,
    obj_exists,
    owner,
    plug_name,
    plug_owners,
    spread,
    unaliased,
)

if TYPE_CHECKING:
    from ..binary.scene_chunks import Attr
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

log = logging.getLogger(__name__)

_LOCKED = "setAttr: The attribute '{}' is locked or connected and cannot be modified."
# A limit of a transform or its switch, with the plug it bounds
_LIMIT = re.compile(r"[mx]([trs][xyz])[le]")
# Why `connectAttr` makes no connection
_UNLIKE = "Data types of source and destination are not compatible."
_NOT_READABLE = "Source attribute must be readable."
_NO_ELEMENT = "Incompatible multi-attribute parent levels."
_CHILD_LOCKED = (
    "setAttr: A child attribute of '{}' is locked or connected and cannot be modified."
)
# `setAttr -type` names that spell numbers, which need no type
_NUMBER_TYPES = frozenset(
    (
        "short2 short3 long2 long3 int32Array float2 float3 double2 double3 double4"
    ).split()
)
_SET_FLAGS = ("lock", "keyable", "channelBox", "type", "clamp", "size", "edit")
# Attributes of the default display layer `setAttr` refuses and takes
_LAYER_KEPT = frozenset(("v", "c", "dt", "ovca", "hpb"))
_LAYER_SET = frozenset(("do", "bnm"))


def _is_number(value: Any) -> bool:
    return isinstance(value, (bool, int, float))


def _number(plug: Attribute, name: str, value: Any, clamp: bool) -> Any:
    """A number `setAttr` takes for a plug, within its limits, whole for a
    kind of whole numbers."""
    assert plug.spec is not None  # the caller found the plug numeric
    kind = plug.spec.kind
    number = float(value)
    limits = _limits(plug)
    low, high = limits.get("minimum"), limits.get("maximum")
    if kind == "time":
        # Maya holds no time to its limits
        low = high = None
    if kind == "bool":
        low, high = [0.0], [1.0]
    if low is not None and number < low[0]:
        if not clamp:
            raise RuntimeError(
                f"setAttr: Cannot set the attribute '{name}' below its minimum "
                f"value of {low[0]:g}."
            )
        number = low[0]
    if high is not None and number > high[0]:
        if not clamp:
            raise RuntimeError(
                f"setAttr: Cannot set the attribute '{name}' past its maximum "
                f"value of {high[0]:g}."
            )
        number = high[0]
    if kind == "bool" or kind in INT_KINDS:
        whole = round_half_away(number)
        return whole != 0 if kind == "bool" else whole
    # Maya keeps the number in centimetres or radians, and gives it back
    # from there
    size = plug.node.scene.units.size(kind)
    return scene_value(number * size, kind, size)


def _numbers(
    attribute: Attribute, name: str, values: tuple[Any, ...], clamp: bool
) -> Any:
    """The value `setAttr` gives a number or a compound of numbers, one
    number per child."""
    spec = attribute.spec
    assert spec is not None  # the caller found the attribute numeric
    plugs = _numbers_of(attribute)
    assert plugs is not None  # the caller found the attribute numeric
    found = []
    for position, plug in enumerate(plugs):
        given = values[position] if position < len(values) else ""
        if given is None:
            given = ""
        if not _is_number(given):
            raise RuntimeError(
                f"setAttr: Error reading data element number {position + 1}: {given}"
            )
        shown = name
        if len(plugs) > 1:
            child = long_name(plug.node, plug.name.rpartition(".")[2])
            shown = f"{name.rpartition('.')[0]}.{child}"
        found.append(_number(plug, shown, given, clamp))
    _check_count(values, len(plugs))
    return found[0] if spec.kind in NUMBER_KINDS else tuple(found)


def _check_count(values: tuple[Any, ...], size: int) -> None:
    """Refuse the values past the `size` a plug takes. Maya passes over the
    first of them."""
    unused = len(values) - size - 1
    if unused > 0:
        raise RuntimeError(
            "setAttr: Too much data was provided. The last"
            f" {unused} elements were not used."
        )


def _unread(position: int, value: Any = None) -> RuntimeError:
    text = "" if value is None else value
    return RuntimeError(
        f"setAttr: Error reading data element number {position}: {text}"
    )


def _array(values: tuple[Any, ...], kind: str) -> list[float]:
    """The array of numbers `setAttr` reads. Its first value is the whole
    array, or one number that makes an array of one."""
    given = values[0]
    items = list(given) if isinstance(given, (list, tuple)) else [given]
    numbers = []
    for item in items:
        if not _is_number(item):
            raise _unread(1, given)
        if kind == "Int32Array":
            # Maya drops what comes after the point
            if not math.isfinite(item) or not -(2**31) <= int(item) < 2**31:
                raise _unread(1, given)
            numbers.append(float(int(item)))
        elif kind == "floatArray":
            numbers.append(float32_or_infinity(float(item)))
        else:
            numbers.append(float(item))
    return numbers


def _matrix(values: tuple[Any, ...], single: bool) -> list[float]:
    """The matrix `setAttr` reads, from one list of 16 numbers or from 16
    numbers given one by one."""
    given = values[0]
    if isinstance(given, str):
        raise NotImplementedError("setAttr of a matrix from the values of a transform")
    numbers = list(given) if isinstance(given, (list, tuple)) else list(values[:16])
    if len(numbers) != 16 or not all(_is_number(number) for number in numbers):
        raise _unread(1, given)
    if given is numbers[0]:
        _check_count(values, 16)
    if single:
        return [float32_or_infinity(float(number)) for number in numbers]
    return [float(number) for number in numbers]


def _tuples(values: tuple[Any, ...], size: int) -> list[tuple[float, ...]]:
    """The vectors or points `setAttr` reads, their count first. A short
    one is filled with 0, and with 1 at the fourth place."""
    count = values[0]
    if isinstance(count, (list, tuple)):
        raise _unread(1, count)
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise NotImplementedError(f"setAttr of an array counted {count!r}")
    found = []
    for position in range(1, count + 1):
        if position >= len(values):
            raise _unread(len(values) + 1)
        item = values[position]
        if not isinstance(item, (list, tuple)) or len(item) > size:
            raise _unread(position + 1, item)
        if not all(_is_number(number) for number in item):
            raise _unread(position + 1, item)
        numbers = [float(number) for number in item]
        found.append(tuple(numbers + [0.0, 0.0, 0.0, 1.0][len(numbers) : size]))
    return found


def _data(
    attribute: Attribute, name: str, values: tuple[Any, ...], type_name: str
) -> Any:
    """The value `setAttr -type` gives an attribute of data."""
    assert attribute.spec is not None  # the caller read its kind
    kind = attribute.spec.kind
    if type_name in _NUMBER_TYPES and kind == "data":
        raise NotImplementedError(f"setAttr of {name}, {type_name} data")
    if type_name != ("matrix" if kind == "fltMatrix" else kind):
        raise RuntimeError(
            f"setAttr: The attribute '{name}' does not accept data of type '{type_name}'."
        )
    if kind in ("matrix", "fltMatrix"):
        return _matrix(values, kind == "fltMatrix")
    if kind in ("vectorArray", "pointArray"):
        return _tuples(values, ARRAY_SIZES[kind])
    if kind in ARRAY_SIZES:
        return _array(values, kind)
    if kind == "string":
        value = values[0]
        if (
            isinstance(value, float)
            or not _is_number(value)
            and not isinstance(value, str)
        ):
            raise NotImplementedError("setAttr of a string from another kind of value")
        _check_count(values, 1)
        return str(value)
    if kind == "stringArray":
        count = values[0]
        if isinstance(count, bool) or not isinstance(count, int):
            raise RuntimeError(f"setAttr: Error reading data element number 1: {count}")
        texts = list(values[1 : count + 1])
        if len(texts) != count or not all(isinstance(text, str) for text in texts):
            raise NotImplementedError("setAttr of a string array with other values")
        return texts
    raise NotImplementedError(f"setAttr -type {type_name}")


def _set_value(
    wiring: Wiring,
    attribute: Attribute,
    name: str,
    values: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    spec = attribute.spec
    if spec is None or spec.kind in ("", "other"):
        raise NotImplementedError(f"setAttr on {name}, of no known kind")
    stood = mirrored(wiring, attribute)
    if stood is not None and attribute._is_numeric():
        # Within the limits of the proxy, the value goes to the plug it
        # stands for
        if stood.locked:
            raise RuntimeError(_LOCKED.format(name))
        _numbers(attribute, name, values, bool(flags.get("clamp")))
        _set_value(wiring, stood, name, values, flags)
        return
    node = attribute.node
    if node.name == "renderLayerManager" and spec.short_name == "crl":
        # Maya takes the number of a render layer only
        raise NotImplementedError(f"setAttr on {name}")
    if node.name == "defaultLayer" and STARTUP_NODES["defaultLayer"] == node.type:
        if spec.short_name in _LAYER_KEPT:
            # Maya keeps how the default display layer shows
            raise RuntimeError(COMMAND_ERROR)
        if spec.short_name not in _LAYER_SET:
            raise NotImplementedError(f"setAttr on {name}, of the default layer")
    if attribute._is_array():
        raise RuntimeError(
            f"setAttr: The attribute '{name}' is a multi. Its values must be set individually."
        )
    # Maya leaves out the compounds above the plug, but for elements
    path = attribute._path
    shown = [part for part in path[:-1] if part[1] is not None]
    plug = f"{node.name}.{long_name(node, path_name([*shown, path[-1]]))}"
    held = []
    under = False
    for driven, source in _drivers(wiring, attribute):
        if holds(wiring, source):
            held.append(driven)
        elif len(driven._path) > len(attribute._path):
            under = True
        else:
            raise RuntimeError(_LOCKED.format(plug))
    if locked_above(attribute):
        raise RuntimeError(_LOCKED.format(plug))
    if under or locked_around(attribute):
        raise RuntimeError(_CHILD_LOCKED.format(plug))
    if is_a(node, "animCurve") and spec.short_name == "i":
        # Kept for the session, and a curve over time reads the time again
        if not node.type.startswith("animCurveT"):
            wiring.held.changed(node, "i")
            wiring.held.hold(
                wiring, attribute, _numbers(attribute, name, values, False)
            )
        return
    if not spec.storable:
        # Maya takes the value and computes the plug again
        raise NotImplementedError(f"setAttr on {name}, which Maya computes")
    type_name = flags.get("type")
    if type_name == "double":
        raise RuntimeError(
            "setAttr: The type 'double' is not the name of a recognized type."
        )
    if attribute._is_numeric():
        size = len(attribute.spec.children) if attribute.spec is not None else 0
        other = str(type_name)[-1:].isdigit() and str(type_name)[-1:] != str(size)
        if type_name is not None and (type_name not in _NUMBER_TYPES or other):
            raise RuntimeError(
                f"setAttr: The attribute '{name}' does not accept data of type '{type_name}'."
            )
        value = _numbers(attribute, name, values, bool(flags.get("clamp")))
        value = within_limits(attribute, value)
    elif type_name is None:
        added = node._added(spec.short_name)
        matrix = spec.kind in ("matrix", "fltMatrix")
        if matrix and added is not None and added.data_type is None:
            # A matrix attribute, where matrix data gets the message below
            raise RuntimeError(COMMAND_ERROR)
        raise RuntimeError(
            f"setAttr: '{name}' is not a simple numeric attribute.  Its values "
            "must be set with a -type flag."
        )
    else:
        value = _data(attribute, name, values, type_name)
    try:
        if held:
            _hold(wiring, attribute, held, value)
        else:
            attribute._write(value)
    except ValueError as error:
        raise RuntimeError(f"setAttr: {error}") from None
    for short in spec.children or (spec.short_name,):
        wiring.held.changed(node, short)
        limit = _LIMIT.fullmatch(short)
        if limit is not None and node.is_transform:
            _bring_within(wiring, node.attr(limit[1]))


def _hold(
    wiring: Wiring, attribute: Attribute, driven: list[Attribute], value: Any
) -> None:
    """Show the numbers set on a plug that curves or constraints drive, in
    place of what they give, and store those of the children nothing drives.
    A plug driven through its compound stays as it is."""
    assert attribute.spec is not None  # its numbers were read
    if not attribute._is_numeric():
        raise NotImplementedError(f"setAttr on {attribute}, which is driven")
    paths = [plug._path for plug in driven]
    if attribute.spec.children:
        if attribute._path in paths:
            return
        given = []
        for name, number in zip(attribute.spec.children, value):
            given.append((_child(attribute, name), number))
    else:
        given = [(attribute, value)]
    for plug, number in given:
        if plug._path in paths:
            if len(given) > 1 and number == resolved(wiring, plug):
                # Maya holds nothing for a number the plug has
                continue
            kind = plug.spec.kind if plug.spec is not None else None
            stored = plug._to_file(number, plug.spec, True, True)
            plug.node._touch(plug, over=True)
            wiring.held.hold(wiring, plug, plug._convert(stored, kind, True))
        elif len(given) > 1:
            plug._write(number)


def _bring_within(wiring: Wiring, plug: Attribute) -> None:
    """Bring the value of a plug within limits that changed. Maya does for
    a locked plug too, and leaves a connected one."""
    if _drivers(wiring, plug):
        return
    kept = within_limits(plug, plug.value)
    if kept != plug.value:
        plug._write(kept)
        wiring.held.changed(plug.node, plug._path[-1][0])


def set_free(
    wiring: Wiring, node: Node, attribute: str, *values: Any, bounded: bool = True
) -> None:
    """Set the numbers of a plug as `setAttr` does, but those locked or
    connected, which Maya's commands leave and say nothing of. Not `bounded`
    goes past the limits `setAttr` keeps to."""
    plug = node.attr(attribute)
    if settable(wiring, plug):
        if bounded or _drivers(wiring, plug):
            set_attr(wiring, (f"{wiring.names.name(node)}.{attribute}", *values), {})
            return
        plug._write(*values, bounded=False)
        if plug.spec is not None:
            wiring.held.changed(node, plug.spec.short_name)
        return
    children = plug.spec.children if plug.spec is not None else ()
    for child, value in zip(children, values):
        set_free(wiring, node, child, value, bounded=bounded)


def set_plug(wiring: Wiring, node: Node, attribute: str, *values: Any) -> None:
    """Set a plug of a node, a text as a string."""
    flags = {"type": "string"} if isinstance(values[0], str) else {}
    set_attr(wiring, (f"{wiring.names.name(node)}.{attribute}", *values), flags)


def set_attr(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    sized = "size" in flags
    check_flags("setAttr", flags, _SET_FLAGS)
    # A size is a hint and the edit flag changes nothing, in Maya too
    flags = {k: v for k, v in flags.items() if k not in ("size", "edit")}
    if not args or args[0] is None:
        raise RuntimeError("setAttr: Error while parsing arguments.")
    if not isinstance(args[0], str):
        raise TypeError(
            f"Invalid argument 1, '{args[0]}'. Expected arguments of type (  list,  )"
        )
    name, values = args[0], args[1:]
    if "." not in name or name.endswith("."):
        raise RuntimeError("setAttr: No attribute was specified.")
    if name.startswith("."):
        raise RuntimeError(f"setAttr: No object matches name: {name}")
    plugs = strings(spread(wiring.names, (name,)))
    node_name, _, attribute_name = name.partition(".")
    holders = having(wiring.names, node_name, attribute_name)
    if len(plugs) == 1 and len(holders) > 1:
        # The numbers go to the plug of every node of that name
        plugs = [
            f"{wiring.names.name(node, path)}.{attribute_name}"
            for node, path in reversed(holders)
        ]
    elif len(plugs) == 1:
        try:
            plugs = elements_named(wiring, name) or plugs
        except (TypeError, ValueError):
            raise RuntimeError(f"setAttr: No object matches name: {name}") from None
    if plugs != [name]:
        _set_several(wiring, plugs, values, flags)
        return
    try:
        attribute = _plug(wiring.names, name)
    except ValueError as error:
        raise RuntimeError(f"setAttr: {error}") from None
    except TypeError:
        raise RuntimeError(f"setAttr: Invalid object name: {name}") from None
    if sized and not attribute._is_array():
        log.warning(
            "setAttr: The attribute '%s' is not part of a multi.  The -size flag "
            "will be ignored.",
            name,
        )
    if sized and not values and not flags:
        return
    if "lock" in flags and attribute.node.locked:
        # Maya then sets no value either
        told = plug_name(attribute.node, path_name(attribute._path))
        before = "setAttr: " if maya_year(attribute.node.scene.version) == 2022 else ""
        raise RuntimeError(
            f"{before}Attribute '{wiring.names.name(attribute.node)}.{told}' is from a locked"
            f" node, so it cannot be {'locked' if flags['lock'] else 'unlocked'}."
        )
    changed = "keyable" in flags and bool(flags["keyable"]) != attribute.keyable
    if "channelBox" in flags:
        changed = changed or bool(flags["channelBox"]) != attribute.channel_box
    if changed:
        _check_shown(attribute, name)
    if values and attribute.name == "wgt" and is_a(attribute.node, "animCurve"):
        plug = f"{wiring.names.name(attribute.node)}.weightedTangents"
        raise RuntimeError(
            f"setAttr: The attribute '{plug}' should be set with the keyTangent command."
        )
    if values:
        _set_value(wiring, attribute, name, values, flags)
        if attribute.name == "ufe" and attribute.node.type == "imagePlane":
            _follow_time(wiring, attribute.node)
    # The plug a proxy stands for holds the lock of both. From Maya 2023 on
    # the two share whether they are keyable and in the channel box too
    stood = stands_for(wiring, attribute)
    shown = [attribute]
    if stood is not None and maya_year(attribute.node.scene.version) > 2022:
        shown.append(stood)
    try:
        if "lock" in flags:
            holder = attribute if stood is None else stood
            holder.locked = bool(flags["lock"])
        for one in shown:
            # The channel box wins when both are asked
            if "keyable" in flags:
                one.keyable = bool(flags["keyable"])
            if "channelBox" in flags:
                one.channel_box = bool(flags["channelBox"])
    except ValueError as error:
        raise RuntimeError(f"setAttr: {error}") from None
    if "keyable" in flags:
        for one in shown:
            _keep_keyable(one, bool(flags["keyable"]))


def _follow_time(wiring: Wiring, node: Node) -> None:
    """Connect the time to the frame of an image plane that shows a sequence,
    and disconnect it from one that no longer does."""
    scene = node.scene
    time, frame = ":time1.outTime", f"{wiring.names.name(node)}.frameExtension"
    sequence = bool(resolved(wiring, node.attr("useFrameExtension")))
    driver = wiring.driver(node, "fe")
    if sequence and driver is None:
        connect_attr(scene, wiring, (time, frame), {})
    elif not sequence and driver is not None:
        through = driver.node
        if through.type == "timeToUnitConversion":
            made = wiring.names.name(through)
            disconnect_attr(scene, wiring, (f"{made}.output", frame), {})
            disconnect_attr(scene, wiring, (time, f"{made}.input"), {})
            scene._remove_nodes([through])


def _check_shown(attribute: Attribute, name: str) -> None:
    """Refuse to change whether the plug of a referenced file is keyable."""
    node = attribute.node
    if not node.is_referenced:
        return
    changes = node._changes
    added = [] if changes is None else changes.added
    if long_name(node, attribute.name.partition(".")[0]) not in added:
        raise RuntimeError(
            f"setAttr: The attribute '{name}' is from a referenced file, thus the"
            " keyable state cannot be changed."
        )


def _set_several(
    wiring: Wiring, words: list[str], values: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """`setAttr` of the plugs a pattern or a range of elements stands for, the
    numbers given shared out in the order of the plugs."""
    plugs = [_plug(wiring.names, word) for word in words]
    if values and ("type" in flags or not plugs[0]._is_numeric()):
        raise NotImplementedError(f"setAttr of {words[0]} and more with a type")
    for position, value in enumerate(values, 1):
        if not _is_number(value):
            raise _unread(position, value)
    size = max(len(plugs[0].spec.children) if plugs[0].spec else 0, 1)
    if values and len(values) < size * len(plugs):
        raise RuntimeError(
            "setAttr: Not enough data was provided. The last 0 items will be skipped."
        )
    if values:
        # Refused before a plug changes
        _check_count(values, size * len(plugs))
        for place, (word, plug) in enumerate(zip(words, plugs)):
            children = plug.spec.children if plug.spec else ()
            for one in [plug, *(plug.node.attr(name) for name in children)]:
                if locked(wiring, one) or wiring.into(one) is not None:
                    raise RuntimeError(_LOCKED.format(word))
            if plug._is_numeric():
                given = values[place * size : (place + 1) * size]
                _numbers(plug, word, given, bool(flags.get("clamp")))
    for place, word in enumerate(words):
        set_attr(wiring, (word, *values[place * size : (place + 1) * size]), flags)


def _keep_keyable(attribute: Attribute, keyable: bool) -> None:
    """Maya keeps whether an attribute a node was given is keyable with
    the attribute itself, in its `addAttr`."""
    spec = attribute.spec
    node = attribute.node
    if spec is None or len(attribute._path) != 1 or attribute._path[0][1] is not None:
        return
    added = node._added_attr(spec.short_name)
    if added is not None and added.has(sc.KEYABLE) != keyable:
        flags = _with(added, sc.KEYABLE, keyable)
        node.scene._edit_attribute(node, added._replace(flags=flags))


def _free_name(scene: Scene, node: Node, name: str) -> str:
    """`name`, or the name Maya gives in its place when a node has it, with
    the next number at its end. The node's own number counts when it has
    shapes."""
    names = scene._names()
    taken = names.is_space(name)
    if not taken:
        try:
            _check_free(names, node, name)
        except ValueError:
            taken = True
    if not taken:
        return name
    shaped = node.is_transform and any(c._is_shape for c in scene._child_nodes(node))
    return names.numbered(name, without=None if shaped else node)


# The words of MEL Maya gives no node, measured in Maya 2022 and 2025
MEL_WORDS = frozenset(
    (
        "alias break case catch catchQuiet continue default do else false float for "
        "global if in int matrix no off on proc return shared source string switch "
        "true vector while yes"
    ).split()
)


def is_legal(text: str) -> bool:
    """Whether Maya leaves the name a command is given as it is."""
    text = text[:-1] if text.endswith("#") else text
    for part in text.lstrip(":").split(":"):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part):
            return False
    return True


def legal_name(text: str) -> str:
    """The name Maya makes of the one a command is given. A character names
    cannot have becomes `_`, those at the start go with the digits, and a
    word of MEL gets a number as a name that is taken does."""
    if not text.isascii():
        raise NotImplementedError(f"the name {text}, with letters other than ASCII")
    namespace, _, name = text.lstrip("|").rpartition(":")
    name = re.sub(r"[^A-Za-z0-9_]", "_", re.sub(r"^[^A-Za-z_]+", "", name))
    if not name:
        raise RuntimeError("New name has no legal characters.")
    namespace = namespace.strip(":")
    if name in MEL_WORDS:
        if namespace:
            # Maya then leaves the namespace out
            raise NotImplementedError(f"the name {text}, a word of MEL")
        name += "1"
    return f"{namespace}:{name}" if namespace else name


def asked_name(names: Names, text: str) -> str:
    """The name Maya makes of the one a command is given, in the current
    namespace unless it starts with a colon. `#` at the end stands for the
    next number."""
    counted = text.endswith("#")
    name = legal_name(text[:-1] if counted else text)
    if not text.startswith(":"):
        name = joined(names.namespace, name)
    return names.scene._names().numbered(name) if counted else name


def _new_name(names: Names, text: str) -> str:
    """The name Maya makes of the one `rename` is given, without a namespace
    the scene lacks."""
    name = asked_name(names, text)
    namespace, _, short = name.rpartition(":")
    if namespace and not names.scene._names().is_space(namespace):
        return short if text.startswith(":") else joined(names.namespace, short)
    return name


def resolved_name(
    names: Names, text: str, dag: bool = False, parent: Node | None = None
) -> str:
    """The name most commands make of the one they are given. With a current
    namespace, Maya looks for a name that is taken again without its first
    colon or without its namespace. DAG nodes under different parents share a
    name."""
    name = _new_name(names, text)
    if names.namespace and ":" in text:
        for other in names.scene._names().get(name, []):
            if not dag or not other.is_dag or other.parent is parent:
                absolute = text.startswith(":")
                rest = text[1:] if absolute else text.rpartition(":")[2]
                return resolved_name(names, rest, dag, parent)
    return name


def rename(
    scene: Scene,
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    name_locked: Sequence[Node],
) -> Node:
    """The node renamed. `name_locked` are the nodes whose names
    `lockNode -lockName` locked."""
    check_flags("rename", flags, ("ignoreShape",))
    words = strings(args)
    if len(words) > 2:
        raise TypeError("Too many objects or values.")
    if not words:
        raise TypeError("Not enough objects for this command (expected at least 1).")
    plug = "." in words[0] and obj_exists(names, (words[0],))
    if len(words) != 2 or plug:
        raise RuntimeError("No valid object to rename was specified.")
    if len(spread(names, (words[0],))) > 1:
        raise RuntimeError("Too many objects specified for rename.")
    try:
        node, _ = names.one(words[0])
    except (ValueError, TypeError):
        raise RuntimeError(f"Invalid path '{words[0]}'.") from None
    if is_startup(node) or node.is_referenced:
        # A node Maya makes in every scene, or one of a referenced file
        raise RuntimeError("Cannot rename a read only node.")
    if any(node is locked for locked in name_locked):
        raise RuntimeError("Cannot rename a node with a locked name.")
    if node.locked:
        raise RuntimeError("Cannot rename a locked node.")
    # A namespace given from the root is made
    absolute = words[1].startswith(":")
    name = (asked_name if absolute else _new_name)(names, words[1])
    space = name.rpartition(":")[0]
    if absolute and not names.scene._names().is_space(space):
        log.warning(
            "Namespace of new name %s does not exist, it will be created.", space
        )
    elif not is_legal(words[1]) or asked_name(names, words[1]) != name:
        log.warning(
            "New name contains invalid characters. Illegal characters were "
            'converted to "_".'
        )
    if name != node.name:
        names.keep(node.name)
        node.rename(_free_name(scene, node, name), shapes=not flags.get("ignoreShape"))
    return node


def lock_node(
    names: Names,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    name_locked: list[Node],
) -> None:
    """Lock or unlock nodes. `lockName` locks or unlocks their names too,
    whatever `lock` says, until the session ends. Maya does not save a
    locked name."""
    check_flags("lockNode", flags, ("lock", "lockName"))
    for node in lockable(names, args):
        node.locked = bool(flags.get("lock", True))
        if "lockName" in flags:
            name_locked[:] = [n for n in name_locked if n is not node]
            if flags["lockName"]:
                name_locked.append(node)


def file_info(scene: Scene, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("fileInfo", flags, ("remove",))
    # Numbers go as their text
    words = [str(w) if isinstance(w, (int, float)) else w for w in args]
    words = strings(tuple(words))
    no_more(words, 2)
    if "remove" in flags:
        if words:
            raise RuntimeError("In -remove mode, fileInfo expects only a keyword")
        scene.remove_file_info(flags["remove"])
        return
    if len(words) != 2:
        raise RuntimeError("fileInfo expects 2 strings: a keyword and a value")
    # Maya stores the value as a MEL string literal reads it
    scene.set_file_info(words[0], quote(words[1])[1:-1])


def _unit(kind: str) -> str:
    """The unit a kind of number is counted in, none for a plain number."""
    if kind in ("linear", "flinear"):
        return "linear"
    if kind in ("angle", "fangle"):
        return "angle"
    return "time" if kind == "time" else ""


def _used(scene: Scene, name: str) -> bool:
    return scene._names().used(name)


def next_name(scene: Scene, name: str) -> str:
    """The name with the number after the highest one in use."""
    return scene._names().numbered(name)


def default_name(names: Names, stem: str) -> str:
    """The stem with its next number, in the current namespace."""
    return in_namespace(names, next_name(names.scene, stem))


def named(
    names: Names,
    flags: dict[str, Any],
    default: str,
    resolve: Callable[[Names, str], str] = resolved_name,
) -> str:
    """The name `resolve` makes of the `name` flag, else the default one."""
    if not flags.get("name"):
        return default_name(names, default)
    return resolve(names, str(flags["name"]))


def _converted(scene: Scene, source: str, destination: str) -> bool:
    """Whether Maya puts a conversion node between two kinds of number. It
    does between a length, an angle or a time and a number of another unit,
    but for a plain number in a scene that counts in centimetres or radians."""
    units = {_unit(source), _unit(destination)}
    if len(units) == 1:
        return False
    if "" not in units or "time" in units:
        return True
    (unit,) = units - {""}
    return scene.units.size(unit) != 1


def _end(wiring: Wiring, text: Any, which: str) -> tuple[Plug, Attribute]:
    """A plug `connectAttr` names, with its attribute."""
    missing = f"The {which} attribute '{text}' cannot be found."
    if not isinstance(text, str):
        raise RuntimeError(missing)
    node_name, _, attribute_name = text.partition(".")
    if len(having(wiring.names, node_name, attribute_name)) > 1:
        # Maya takes one of them
        raise NotImplementedError(f"{text}, a plug several nodes have")
    try:
        plug = wiring.plug(text)
        attribute = plug.node.attr(instanced(plug))
    except (ValueError, TypeError):
        raise RuntimeError(missing) from None
    if not plug.attribute or attribute._unindexed_multi(len(attribute._path) - 1):
        # A plug under the elements of a multi needs an element
        raise RuntimeError(missing)
    return plug, attribute


def _stored(plug: Plug, attribute: Attribute) -> Plug:
    """The plug as a file names it. A multi with an element per instance
    of its node goes with no index, the path of the node tells the element."""
    parts = []
    for part in path_name(attribute._path).split("."):
        bare = Plug(plug.node, plug.instance, part.partition("[")[0])
        parts.append(bare.attribute if instanced(bare) == part else part)
    return Plug(plug.node, plug.instance, ".".join(parts))


def _told(attribute: Attribute) -> str:
    """A plug as `connectAttr` tells it, the node then every attribute down
    to it by long name, with no index."""
    node = attribute.node
    names = [long_name(node, name) for name, _ in attribute._path]
    return f"{node.name}.{'.'.join(names)}"


def _numbers_of(attribute: Attribute) -> list[Attribute] | None:
    """The plugs of a number or of a compound of numbers, None for another kind."""
    spec = attribute.spec
    if spec is None or not attribute._is_numeric():
        return None
    if spec.kind in NUMBER_KINDS:
        return [attribute]
    return [_child(attribute, name) for name in spec.children]


def _alike(source: Attribute, destination: Attribute) -> bool:
    """Whether two compounds have as many children, each a number of the
    other or a compound alike, as `drawInfo` and `drawOverride`."""
    given, taken = source.spec, destination.spec
    assert given is not None and taken is not None  # compounds have specs
    if len(given.children) != len(taken.children):
        return False
    for name, other in zip(given.children, taken.children):
        child, end = _child(source, name), _child(destination, other)
        kinds = (
            child.spec.kind if child.spec else None,
            end.spec.kind if end.spec else None,
        )
        if kinds == ("compound", "compound"):
            if not _alike(child, end):
                return False
        elif kinds[0] != kinds[1] and not (set(kinds) <= NUMBER_KINDS):
            return False
    return True


_GEOMETRY_KINDS = frozenset(("mesh", "nurbsCurve", "nurbsSurface", "lattice"))


def _passes_geometry(plug: Attribute) -> bool:
    """Whether a plug is a deformer's input or output geometry."""
    spec = plug.spec
    return (
        spec is not None
        and spec.short_name in ("ig", "og")
        and is_a(plug.node, "geometryFilter")
    )


def _cannot(ends: Sequence[str]) -> str:
    return f"The attribute {ends[0]} cannot be connected to {ends[1]}."


def _not_made(ends: Sequence[str], why: str) -> str:
    return f"Connection not made: {ends[0]} -> {ends[1]}.  {why}\n{_cannot(ends)}"


def _check_kinds(
    source: Attribute, destination: Attribute, ends: Sequence[str]
) -> None:
    """Refuse the connections Maya refuses for the kinds of their ends, named
    as `ends`."""
    refused = _not_made(ends, _UNLIKE)
    given, taken = source.spec, destination.spec
    if given is None or taken is None:
        raise NotImplementedError("connectAttr on a plug of no known kind")
    if not _details(source).readable:
        raise RuntimeError(_not_made(ends, _NOT_READABLE))
    if not _details(destination).writable:
        if (
            taken.kind in (given.kind, "message")
            or _numbers_of(source)
            and _numbers_of(destination)
        ):
            raise RuntimeError(_cannot(ends))
        raise RuntimeError(refused)
    if given.kind in _ANY_KINDS or taken.kind in _ANY_KINDS:
        return
    numbers, others = _numbers_of(source), _numbers_of(destination)
    if numbers is not None and taken.kind == "message":
        # Maya connects a number to a message it can write
        return
    if numbers is None and others is None:
        kinds = {given.kind, taken.kind}
        if "data" in kinds and kinds & _GEOMETRY_KINDS:
            # Deformers take and give geometry through plugs of any data
            return
        if (
            kinds == {"data"}
            and _passes_geometry(source)
            and _passes_geometry(destination)
        ):
            # Deformers in a chain hand each other geometry of any kind
            return
        if given.kind == taken.kind == "compound" and _alike(source, destination):
            # Maya connects compounds whose children match in turn
            return
        if given.kind != taken.kind or given.kind in ("compound", "data"):
            raise NotImplementedError(f"connectAttr from {given.kind} to {taken.kind}")
        return
    if numbers is None or others is None or len(numbers) < len(others):
        if given.kind == "message":
            # Maya connects it, and the number keeps its value
            raise NotImplementedError("connectAttr from a message to a number")
        if numbers and others:
            first, other = numbers[0].spec, others[0].spec
            assert first is not None and other is not None  # numbers have one
            if _converted(source.node.scene, first.kind, other.kind):
                # Maya connects them through a conversion node
                raise NotImplementedError("connectAttr of numbers in other units")
        raise RuntimeError(refused)
    if len(numbers) != len(others):
        first, other = numbers[0].spec, others[0].spec
        assert first is not None and other is not None  # numbers have one
        if first.kind == other.kind:
            raise RuntimeError(refused)
        # Maya connects them through a conversion node
        raise NotImplementedError("connectAttr from a compound to a number")


def _conversion(
    scene: Scene, source: Attribute, destination: Attribute
) -> tuple[str, float] | None:
    """The type and the factor of the node Maya puts between two plugs of
    numbers in different units, None when it puts none. The factor takes
    the source from internal units to the scene's, then to the internal
    units of the destination."""
    numbers, others = _numbers_of(source), _numbers_of(destination)
    if numbers is None or others is None:
        return None
    found = set()
    for number, other in zip(numbers, others):
        assert number.spec is not None and other.spec is not None  # numbers have one
        given, taken = number.spec.kind, other.spec.kind
        if not _converted(scene, given, taken):
            found.add(None)
            continue
        units = scene.units
        factor = units.conversion_size(given) ** -1 * units.conversion_size(taken)
        node_type = "unitConversion"
        if given == "time":
            node_type = "timeToUnitConversion"
        elif taken == "time":
            node_type = "unitToTimeConversion"
        found.add((node_type, factor))
    if len(found) > 1:
        raise NotImplementedError("connectAttr of children in different units")
    return found.pop() if found else None


def convert_from(
    scene: Scene, wiring: Wiring, source: Plug, conversion: tuple[str, float]
) -> Plug:
    """The output of a new conversion node of that type and factor, fed by
    a plug."""
    node_type, factor = conversion
    middle = scene._create_node(node_type, next_name(scene, node_type), None)
    middle.attr("cf").value = factor
    given = wiring.plug(f"{middle.name}.i")
    wiring.connect(source, given)
    return wiring.plug(f"{middle.name}.o")


def redrive(scene: Scene, wiring: Wiring, position: int, source: Plug) -> None:
    """Drive the plug of a connection from another plug. The connection
    stays where it is, as Maya lists it."""
    record = wiring.record(position)
    if record is None:
        _, destination = wiring.links[position]
        raise NotImplementedError(
            f"another driver for {wiring.name(destination)}, which Maya connects"
        )
    scene._redrive(record, source)
    wiring.redrive(position, source)


def link(
    scene: Scene,
    wiring: Wiring,
    plug: Plug,
    source: Attribute,
    other: Plug,
    destination: Attribute,
    conversion: tuple[str, float] | None,
    next_available: bool = False,
) -> None:
    """Connect two plugs, through a new conversion node of that type and
    factor when there is one, with no check."""
    stored, end = _stored(plug, source), _stored(other, destination)
    if conversion is not None:
        stored = convert_from(scene, wiring, stored, conversion)
    wiring.connect(stored, end, next_available)


def two_plugs(args: tuple[Any, ...]) -> tuple[Any, ...]:
    """The source and the destination `connectAttr` and `disconnectAttr`
    are given, empty for `None`."""
    for place, arg in enumerate(args[:2], 1):
        if isinstance(arg, (list, tuple)):
            raise TypeError(
                f"Invalid argument {place}, '{arg}'. Expected arguments of type ( ,  )"
            )
    no_more(args, 2)
    return tuple("" if arg is None else arg for arg in args)


def connect_attr(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> str:
    check_flags("connectAttr", flags, ("force", "nextAvailable", "lock"))
    args = first_of(wiring.names, two_plugs(args))
    given = (*args, "", "")
    plug, source = _end(wiring, given[0], "source")
    other, destination = _end(wiring, given[1], "destination")
    ends = (f"'{wiring.name(plug)}'", f"'{wiring.name(other)}'")
    if source.node is destination.node and source._path == destination._path:
        raise RuntimeError(f"Cannot connect attribute {ends[1]} to itself.")
    next_available = bool(flags.get("nextAvailable"))
    shown = [f"'{wiring.name(end, indexed=True)}'" for end in (plug, other)]
    if source._is_array():
        raise NotImplementedError("connectAttr from a multi with no index")
    if destination._is_array():
        if (
            not next_available
            and destination.spec
            and destination.spec.kind == "message"
        ):
            # Maya connects a number to the whole multi
            raise NotImplementedError(f"connectAttr to {args[1]}, a multi of messages")
        if not next_available:
            numbers, others = _numbers_of(source), _numbers_of(destination)
            alike = numbers and others and len(numbers) == len(others)
            why = _NO_ELEMENT if alike else _UNLIKE
            raise RuntimeError(_not_made(shown, why))
        if not _details(destination).indexless:
            log.warning("Can't specify -na when connecting attribute %s to %s.", *ends)
            raise RuntimeError(COMMAND_ERROR)
        for _, driver, driven in wiring.entries(source.node):
            if driven.node is not destination.node or not wiring.same(driver, plug):
                continue
            path = driven.node.attr(instanced(driven))._path
            if [*path[:-1], (path[-1][0], None)] == destination._path:
                raise RuntimeError(f"{shown[0]} is already connected to {ends[1]}.")
    elif next_available:
        log.warning("Can't specify -na when connecting attribute %s to %s.", *ends)
        raise RuntimeError(COMMAND_ERROR)
    _check_kinds(source, destination, shown)
    held = f"The attribute '{wiring.name(other)}' is locked and cannot be connected."
    told = f"Connected {_told(source)} to {_told(destination)}."
    replaced = None
    entries = [] if next_available else wiring.entries(destination.node)
    for position, driver, driven in entries:
        if driven.node is not destination.node:
            continue
        if destination.node.attr(instanced(driven))._path != destination._path:
            continue
        if wiring.same(driver, plug):
            log.warning("%s is already connected to %s.", *ends)
            if not flags.get("force"):
                raise RuntimeError(COMMAND_ERROR)
            wiring.redrive(position, driver)
            return told
        if not flags.get("force"):
            record = wiring.record(position)
            where = ""
            if record is not None and scene._storage.part_of(record) is not None:
                where = " in a referenced file"
            raise RuntimeError(
                f"'{wiring.name(other)}' already has an incoming connection from "
                f"'{wiring.name(driver)}'{where}."
            )
        replaced = position
    if destination.locked:
        raise RuntimeError(held)
    conversion = _conversion(scene, source, destination)
    if replaced is not None:
        record = wiring.record(replaced)
        if record is None:
            # A connection no file holds
            raise NotImplementedError(f"connectAttr -force over what drives {args[1]}")
        # A conversion node that drove the plug stays, with its input
        scene._disconnect_all([record])
        wiring.drop(replaced)
    link(scene, wiring, plug, source, other, destination, conversion, next_available)
    if flags.get("lock") and not next_available:
        # Maya locks nothing with `-nextAvailable`
        destination.locked = True
    return told


def given_by(wiring: Wiring, attribute: Attribute) -> Given | None:
    """What a plug gives a placeholder, None for a value that is not
    known, a shape or one Maya computes."""
    spec = attribute.spec
    if spec is None:
        return None
    if spec.kind == "other" and attribute.node.type == "reference":
        return placeholder_value(attribute._exact_records())
    if spec.kind == "message":
        return Given("double", [0.0])
    try:
        if spec.kind == "string":
            text = resolved(wiring, attribute)
            return Given("string", text or "")
        if spec.kind == "matrix":
            return Given("matrix", list(resolved(wiring, attribute)))
        if spec.kind in NUMBER_KINDS:
            number = internal(wiring, attribute)
            if spec.kind == "time":
                number /= TICKS_PER_SECOND
            return Given("double", [number])
        if spec.children and attribute._is_numeric():
            path = attribute.name
            numbers = []
            for child in spec.children:
                numbers.append(internal(wiring, attribute.node.attr(f"{path}.{child}")))
            single = spec.kind in ("float2", "float3")
            return Given(f"{'float' if single else 'double'}{len(numbers)}", numbers)
    except NotImplementedError:
        return None
    return None


_SHAPE_KINDS = frozenset(("mesh", "nurbsCurve", "nurbsSurface", "lattice", "subd"))


def _kept(wiring: Wiring, element: Attribute) -> Any:
    """The value a plug keeps once disconnected, the one its source gave,
    None for a plug that keeps none."""
    spec = element.spec
    if spec is not None and spec.kind == "other" and _drivers(wiring, element):
        if element.node.type in CONVERSIONS:
            return _passed(wiring, element, frozenset())
        if element.node.type == "reference":
            for _, source in _drivers(wiring, element):
                return given_by(wiring, source.node.attr(instanced(source)))
        # Maya keeps what the plug was passed, of no kind it can be set to
        raise NotImplementedError(f"disconnectAttr of {element}, which keeps its input")
    if spec is None or spec.kind == "message" or spec.kind in _ANY_KINDS:
        return None
    if spec.short_name == "igt" and element.node.type == "blendShape":
        # The geometry module sets attributes
        from .geometry import target_kept

        return target_kept(wiring, element)
    if spec.short_name in ("ig", "orggeom") and is_a(element.node, "geometryFilter"):
        # No file holds the geometry a deformer was given
        return None
    # No edit holds the geometry of a shape
    kept = element.node._is_shape and not element.node.is_referenced
    if kept and spec.kind in _SHAPE_KINDS and _drivers(wiring, element):
        # The geometry module sets attributes
        from .geometry import history

        # Maya leaves the shape as its source made it, a mesh without the
        # component tags of a creator
        given = history(wiring, element.node)
        if given is None or given.creator is None or given.original is not None:
            raise NotImplementedError(
                f"disconnectAttr of {element}, which keeps its {spec.kind}"
            )
        return given.created._replace(tags=[])
    behaviour = _details(element).disconnect_behaviour
    if behaviour == 1 and any(index is not None for _, index in element._path):
        # Maya resets nothing in the elements of a multi
        behaviour = 2
    if behaviour != 2 or not spec.storable:
        # The element goes, or goes back to its default
        if element._exact_records():
            raise NotImplementedError(
                f"disconnectAttr of {element}, which holds a value"
            )
        if behaviour == 1 and element.node.is_referenced and element._is_numeric():
            # An edit then holds the default
            return element.value
        return None
    if spec.kind in ("matrix", "fltMatrix"):
        given = resolved(wiring, element)
        if not isinstance(given, list):
            return None
        if spec.kind == "fltMatrix":
            given = [float32_or_infinity(number) for number in given]
        return given
    if not element._is_numeric() and spec.kind != "string":
        raise NotImplementedError(
            f"disconnectAttr of {element}, which keeps its {spec.kind}"
        )
    return resolved(wiring, element)


def write_kept(element: Attribute, value: Any) -> None:
    """Store the value a plug keeps once disconnected, a locked one too."""
    if isinstance(value, Created):
        # The geometry module sets attributes
        from .geometry import keep_made

        keep_made(element.node, value)
    elif element.spec is not None and element.spec.short_name == "igt":
        from .geometry import keep_target

        keep_target(element, value)
    elif isinstance(value, Given):
        index = element._path[-1][1]
        assert index is not None  # a placeholder is an element
        write_placeholder(element.node._record, index[0], value)
        element.node._forget_records()
    elif element.spec is not None and element.spec.kind == "other":
        element._add_record([value])
    else:
        element._write(value)


def _broken_ends(
    wiring: Wiring, args: tuple[Any, ...]
) -> tuple[tuple[Plug, Attribute], tuple[Plug, Attribute]]:
    """The plugs `disconnectAttr` names, with Maya's errors for all that
    are missing, the destination told first."""
    found = []
    told = []
    for which, text in (("destination", args[1]), ("source", args[0])):
        try:
            found.append(_end(wiring, text, which))
        except NotImplementedError:
            raise
        except RuntimeError as problem:
            # A node named with no attribute has other texts
            bare = "." not in text and bool(wiring.names.find(text))
            text = str(problem)
            if which == "source":
                if not bare:
                    told.append("No source attribute was specified.")
            elif bare:
                text = "The destination attribute cannot be found."
            elif maya_year(wiring.names.scene.version) <= 2022:
                # Maya 2022 names the source
                text = f"The destination attribute '{args[0]}' cannot be found."
            told.append(text)
    if told:
        raise RuntimeError("\n".join(told))
    return found[1], found[0]


def disconnect_attr(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[str, Node | None]:
    """What Maya prints, and a conversion node the connection went through,
    which Maya deletes."""
    check_flags("disconnectAttr", flags, ("nextAvailable",))
    (plug, source), (other, destination) = _broken_ends(wiring, (*args, "", ""))
    # With `nextAvailable` a multi stands for its elements
    loose = bool(flags.get("nextAvailable")) and destination._is_array()
    found = None
    through = None
    for position, driver, driven in wiring.entries(destination.node):
        if driven.node is not destination.node:
            continue
        element = destination.node.attr(instanced(driven))
        if loose:
            if element._path[:-1] != destination._path[:-1]:
                continue
            if element._path[-1][0] != destination._path[-1][0]:
                continue
        elif element._path != destination._path:
            continue
        if wiring.same(driver, plug):
            found = (position, element)
        elif driver.node.type in CONVERSIONS:
            for _, inner, end in wiring.entries(driver.node):
                if end.node is driver.node and wiring.same(inner, plug):
                    through = (position, element, driver.node)
    middle = None
    if found is None and through is not None:
        found = through[:2]
        middle = through[2]
        if len(wiring.ends(middle)[1]) > 1:
            # Maya then gives the node and its other connections an odd state
            raise NotImplementedError(f"disconnectAttr through {middle.name}, shared")
    ends = (f"'{wiring.name(plug)}'", f"'{wiring.name(other)}'")
    if found is None:
        raise RuntimeError(
            f"There is no connection from {ends[0]} to {ends[1]} to disconnect"
        )
    if flags.get("nextAvailable") and not loose:
        log.warning("Can't specify -na when disconnecting attribute %s from %s.", *ends)
    position, element = found
    if locked(wiring, element):
        raise RuntimeError(
            f"The attribute '{wiring.name(other)}' is locked and cannot be"
            " disconnected."
        )
    nodes = (source.node, element.node)
    if all(STARTUP_NODES.get(end.name) == end.type for end in nodes):
        # The layer managers keep their default layers
        return "Can not disconnect.", None
    _unwire(scene, wiring, position, element)
    drop_targets(scene, wiring, [element])
    return f"Disconnect {_told(source)} from {_told(element)}.", middle


def drop_targets(scene: Scene, wiring: Wiring, lost: list[Attribute]) -> None:
    """Remove the targets of constraints that nothing but their weight goes
    into any more, with their weights, as Maya does once the last of their
    connections is broken. `lost` holds the plugs that lost one."""
    seen = set()
    for plug in lost:
        node = plug.node
        path = plug._path
        name, index = path[0]
        if name != "tg" or index is None or path[-1][0] == "tw":
            continue
        if not is_a(node, "constraint") or (id(node), index[0]) in seen:
            continue
        seen.add((id(node), index[0]))
        fed = False
        for _, source, destination in wiring.entries(node):
            if source.node is not node:
                held = node.attr(instanced(destination))._path
                fed = fed or held[0] == path[0]
        if fed:
            continue
        word = f"{wiring.names.name(node)}.tg[{index[0]}]"
        remove_multi_instance(scene, wiring, (word,), {"break": True})
        weight = node._added(f"w{index[0]}")
        if weight is not None:
            drop_attribute(scene, wiring, node, node.attr(weight.short_name))


def rename_attr(
    scene: Scene, names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> str:
    """Rename an attribute a node's file adds, its long and short names."""
    check_flags("renameAttr", flags, ())
    words = strings(first_of(names, args))
    plug, new = words if len(words) == 2 else ("", "")
    node_name, _, attribute = plug.partition(".")
    if not node_name or not attribute or "." in attribute:
        raise RuntimeError("Give an old attribute name and a new attribute name.")
    if "." in new or new[:1].isdigit() or new.startswith("-") or new.endswith(":"):
        raise RuntimeError("Give an old attribute name and a new attribute name.")
    if not names.find(node_name):
        raise RuntimeError("No object matches name")
    owners = having(names, node_name, attribute)
    if len(owners) > 1 and ("*" in node_name or "?" in node_name):
        node = owners[0][0]
        log.warning(
            "Too many objects specified for rename.  Using %s.", names.name(node)
        )
    else:
        node, _ = names.one(node_name)
    found = has_attribute(node, attribute) and "[" not in attribute
    spec = node.attr(attribute).spec if found else None
    old = None if spec is None else node._added_attr(spec.short_name)
    if old is None:
        raise RuntimeError("No valid object to rename was specified.")
    if node.locked:
        raise RuntimeError("Can't rename an attribute of a locked node.")
    if node.attr(attribute)._current_flags().locked:
        raise RuntimeError("Can't rename a locked attribute")
    # Maya leaves the namespace out
    name = re.sub(r"[^A-Za-z0-9_]", "_", new.rpartition(":")[2])
    if not new.isascii() or not name or new.startswith(":") or name in MEL_WORDS:
        raise NotImplementedError(f"renameAttr to the name {new!r}")
    if node._short_name(name) in node._specs():
        own = name in (old.long_name, old.short_name)
        year = maya_year(scene.version)
        if own and 2022 < year < 2025:
            raise NotImplementedError(f"renameAttr of {plug} to its own name {name}")
        if not own or year < 2025:
            raise RuntimeError("An attribute with the given name already exists.")
    if node.type == "reference" or node.is_default:
        raise NotImplementedError(f"renameAttr on {node.name}")
    # A short name other than the long one stays, as in Maya
    short = name if old.short_name == old.long_name else old.short_name
    scene._rename_attribute(node, old, old._replace(long_name=name, short_name=short))
    return name


# What an alias is made of. Maya refuses the words of `_NOT_ALIASES` too
_ALIAS = re.compile(r"[A-Za-z_][A-Za-z0-9_\t-]*")
_NOT_ALIASES = ("notes",)


def alias_attr(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> Any:
    """Give plugs an alias, pairs of an alias and a plug, or with `remove`
    take aliases away. With `query`, the aliases of a node, or the alias of
    a plug."""
    check_flags("aliasAttr", flags, ("query", "remove"))
    words = strings(args)
    if flags.get("query"):
        return _aliases_asked(wiring.names, words)
    if not words:
        raise RuntimeError(COMMAND_ERROR)
    # Maya goes on after a plug or a name it cannot take
    refused = []
    if flags.get("remove"):
        for word in words:
            try:
                _remove_alias(scene, wiring, word)
            except NotImplementedError:
                raise
            except RuntimeError as error:
                refused.append(str(error))
        if refused:
            raise RuntimeError(_told_of(refused))
        return None
    if len(words) % 2:
        raise RuntimeError("You must specify pairs of 'alias' and 'attr'.")
    pairs = list(zip(words[::2], words[1::2]))
    for alias, plug in pairs:
        try:
            node, target = _alias_asked(wiring.names, alias, plug)
        except NotImplementedError:
            raise
        except RuntimeError as error:
            refused.append(str(error))
            continue
        _add_alias(scene, wiring.names, node, alias, target)
    if len(refused) == len(pairs):
        raise RuntimeError(_told_of(refused))
    return 1


def _told_of(refused: list[str]) -> str:
    """The error of a command that goes on after what it refuses, which says
    nothing of what fails with no text."""
    told = [text for text in refused if text != COMMAND_ERROR]
    return "\n".join(told) or COMMAND_ERROR


def _aliases_asked(names: Names, words: list[str]) -> Any:
    found = []
    for word in words:
        node_name, dot, attribute = word.partition(".")
        try:
            node, _ = names.one(node_name)
        except (ValueError, TypeError):
            # Maya answers nothing for a name no node has
            continue
        attribute = unaliased(node, attribute)
        if not dot or has_attribute(node, attribute):
            found.append((node, attribute))
    if not found:
        return None
    node, attribute = found[0]
    if len(found) > 1:
        log.warning("'%s' is not a unique name.  Cannot query.", names.name(node))
    aliases = node.aliases()
    if not attribute:
        # Maya lists them by the name of the plug each stands for
        pairs = []
        for alias in sorted(aliases, key=lambda name: aliases[name]):
            pairs += [alias, aliases[alias]]
        return pairs or None
    target = _long_plug(node, attribute)
    for alias, aliased in aliases.items():
        if aliased == target:
            return alias
    return ""


def _aliased_plug(names: Names, plug: str, doing: str) -> tuple[Node, str, str]:
    """The node, its path and the attribute of a plug `aliasAttr` is given."""
    node_name, dot, attribute = plug.partition(".")
    try:
        node, path = names.one(node_name)
        parts = dot and plug_owners(names, plug)[1]
        if dot:
            node, path = owner(names, node_name, attribute)
    except (TypeError, ValueError):
        # Maya says the same of a node it does not find
        raise RuntimeError(f"'{plug}' is not a unique name.  {doing}") from None
    if not dot or parts:
        raise RuntimeError(COMMAND_ERROR)
    attribute = unaliased(node, attribute)
    if not (has_attribute(node, attribute) and indexed(node, attribute)):
        raise RuntimeError(f"'{plug}' is not a unique name.  {doing}")
    # A multi with an element per instance is named with its index
    short = node._short_name(attribute)
    return node, path, _long_plug(node, instanced(plug_at(node, path, short)))


def _alias_asked(names: Names, alias: str, plug: str) -> tuple[Node, str]:
    """The node and the attribute to give an alias."""
    if alias in _NOT_ALIASES:
        log.warning("'%s' is not a valid alias. It is a reserved keyword.", alias)
        raise RuntimeError(COMMAND_ERROR)
    if re.search(r"[#.:|\[\] ]", alias):
        log.warning(
            "'%s' is not a valid alias. "
            "Aliases cannot contain reserved symbols or spaces.",
            alias,
        )
        raise RuntimeError(COMMAND_ERROR)
    if not _ALIAS.fullmatch(alias):
        log.warning("Requested alias '%s' is not a valid attribute alias name.", alias)
        raise RuntimeError(COMMAND_ERROR)
    node, _, target = _aliased_plug(names, plug, "Cannot add alias.")
    return node, target


def _add_alias(scene: Scene, names: Names, node: Node, alias: str, target: str) -> None:
    aliases = node.aliases()
    if alias in aliases or node.attr(alias).spec is not None:
        raise RuntimeError(
            f"Object will not allow alias '{alias}' to be set.  "
            "Possibly because an attribute of that name already exists."
        )
    aliases = {name: aliased for name, aliased in aliases.items() if aliased != target}
    aliases[alias] = target
    store_aliases(scene, names, node, aliases)


def _remove_alias(scene: Scene, wiring: Wiring, plug: str) -> None:
    names = wiring.names
    node, path, target = _aliased_plug(names, plug, "Cannot remove alias.")
    aliases = node.aliases()
    if target not in aliases.values():
        shown = f"{names.name(node, path)}.{target}"
        raise RuntimeError(
            f"Object will not allow alias '{shown}' to be removed.  "
            "Possibly because that attribute has no alias."
        )
    drop_alias(wiring, node, target)


def drop_alias(wiring: Wiring, node: Node, plug: str) -> None:
    """Take the alias of a plug, by long names, from a node."""
    scene = node.scene
    aliases = {name: held for name, held in node.aliases().items() if held != plug}
    if aliases:
        store_aliases(scene, wiring.names, node, aliases)
        return
    scene._set_aliases(node, [])
    if not node.locked:
        # The attribute that holds them goes with the last one
        drop_attribute(scene, wiring, node, node.attr("attributeAliasList"))


def _long_plug(node: Node, attribute: str) -> str:
    """A plug of the node by long names, with its indices, as aliases name
    it. A plug under no element of a multi goes by its own name."""
    path = node.attr(attribute)._path
    indices = [index for _, index in path[:-1] if index is not None]
    if not indices:
        path = path[-1:]
    parts = []
    for name, index in path:
        text = long_name(node, name)
        if index is not None:
            text += index_text(*index)
        parts.append(text)
    return ".".join(parts)


# The `addAttr` flags of the attribute that holds the aliases of a node
ALIAS_FLAGS = {
    "cachedInternally": True,
    "hidden": True,
    "shortName": "aal",
    "longName": "attributeAliasList",
    "dataType": "attributeAlias",
}


def store_aliases(
    scene: Scene, names: Names, node: Node, aliases: dict[str, str]
) -> None:
    """Store the aliases of a node, in the attribute that holds them."""
    if "aal" not in node._added_names.values():
        add_attr(scene, names, {}, (names.name(node),), ALIAS_FLAGS)
    pairs = []
    for alias, target in aliases.items():
        pairs += [alias, target]
    node.scene._set_aliases(node, pairs)


def remove_multi_instance(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """Remove an element of a multi, with `break` its connections first. Of
    a range, the first element there is. A multi with no index stays as it
    is."""
    check_flags("removeMultiInstance", flags, ("break",))
    words = strings(args)
    no_more(words, 1)
    text = words[0] if words else ""
    node, name = _multi_named(wiring.names, text)
    if node is None:
        raise RuntimeError("The attribute cannot be found.")
    leaf, bracket, _ = name.rpartition(".")[2].partition("[")
    if not bracket:
        if not node.attr(name)._is_array():
            raise RuntimeError(f"The attribute '{text}' is not a multi attribute.")
        return
    multi = name[: name.rindex("[")]
    asked = name[len(multi) + 1 : -1]
    if asked == "*" or ":" in asked:
        low, _, high = asked.partition(":")
        # With an end left out too it is the whole multi
        first, last = (int(low), int(high)) if low and high else (0, sys.maxsize)
        there = []
        for index in node.attr(multi)._element_indices():
            if first <= index <= last:
                there.append(index)
        if not there:
            if low and high:
                return
            raise RuntimeError("The attribute cannot be found.")
        name = f"{multi}[{there[0]}]"
    element = node.attr(name)
    path = element._path
    shown = f"{wiring.names.name(node)}.{_long_plug(node, name)}"
    if element.locked:
        raise RuntimeError(
            f"Cannot delete locked attribute '{long_name(node, leaf)}'.\n"
            f"Cannot remove locked attribute '{shown}'."
        )
    found = _wired_below(wiring, node, path)
    if found is not None and not flags.get("break"):
        raise RuntimeError(
            f"The attribute '{shown}' is connected and -b true was not specified"
        )
    while found is not None:
        position, driven = found
        _unwire(scene, wiring, position, driven, keep=False)
        found = _wired_below(wiring, node, path)
    element._remove_element()


_WHOLE = re.compile(r"\[(?:\*|\d*:|:\d+)\]")


def _multi_named(names: Names, text: str) -> tuple[Node | None, str]:
    """The node and the attribute a plug names, no node for one that is not
    there. `[*]` stands for every element, as a range with no end does."""
    node_name, _, attribute = text.partition(".")
    whole = _WHOLE.sub("[0]", attribute)
    if not whole or not names.find(node_name):
        return None, ""
    try:
        node, _ = owner(names, node_name, whole)
    except ValueError:
        return None, ""
    if not has_attribute(node, unaliased(node, whole)):
        return None, ""
    return node, unaliased(node, attribute)


def _wired_below(
    wiring: Wiring, node: Node, path: list[Any]
) -> tuple[int, Attribute] | None:
    """A connection from or into a plug at or under `path`, with the plug it
    drives."""
    for position, source, destination in wiring.entries(node):
        for end in (source, destination):
            if end.node is not node:
                continue
            if node.attr(instanced(end))._path[: len(path)] == path:
                driven = destination.node.attr(instanced(destination))
                return position, driven
    return None


def _unwire(
    scene: Scene, wiring: Wiring, position: int, element: Attribute, keep: bool = True
) -> None:
    """Remove the connection at `position`, which drives `element`. The plug
    keeps the value its source gave, unless `keep` is off."""
    record = wiring.record(position)
    if record is None:
        raise NotImplementedError("disconnectAttr of a connection no file holds")
    kept = _kept(wiring, element) if keep else None
    # The last input of a curve, which no file keeps
    last = None
    if keep and element.name == "i" and is_a(element.node, "animCurve"):
        last = resolved(wiring, element)
    scene._disconnect_all([record])
    wiring.drop(position)
    if last is not None:
        wiring.held.hold(wiring, element, last)
    if kept is not None and not _drivers(wiring, element):
        write_kept(element, kept)


# `addAttr` flags that take a text, a number, and a state
_ADD_TEXTS = (
    "longName",
    "shortName",
    "niceName",
    "attributeType",
    "dataType",
    "enumName",
    "parent",
)
_ADD_NUMBERS = (
    "defaultValue",
    "minValue",
    "maxValue",
    "softMinValue",
    "softMaxValue",
    "numberOfChildren",
    "disconnectBehaviour",
)
_ADD_STATES = (
    "multi",
    "indexMatters",
    "keyable",
    "hidden",
    "storable",
    "readable",
    "writable",
    "cachedInternally",
    "internalSet",
    "usedAsColor",
    "usedAsFilename",
)
# The short spelling `.ma` files give each flag
_ADD_SHORT = {long: f"-{short}" for short, long in COMMAND_FLAGS["addAttr"].items()}
_ADD_FLAGS = (*_ADD_TEXTS, *_ADD_NUMBERS, *_ADD_STATES, "category")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NO_ITEM = "Found no valid items to add the attribute to."
_NONE_TO_ADD_TO = "New attribute cannot be added; no node(s) selected."


class Compound:
    """A compound attribute being added to a node. Maya makes it once its
    children are all there, and so does `addAttr`."""

    def __init__(self, attr: Attr, parent: Compound | None) -> None:
        self.attr = attr
        self.parent = parent
        self.children: list[Attr | Compound] = []

    def complete(self) -> bool:
        if len(self.children) < self.attr.children:
            return False
        for child in self.children:
            if isinstance(child, Compound) and not child.complete():
                return False
        return True

    def attrs(self) -> list[Attr]:
        """The compound then what is under it, in the order it was added."""
        found = [self.attr]
        for child in self.children:
            found += child.attrs() if isinstance(child, Compound) else [child]
        return found


# The children of the attribute types that are compounds
_CHILD_COUNTS: dict[str, int | None] = {
    "compound": None,
    "reflectance": 3,
    "spectrum": 3,
}
for _type in ("double", "float", "long", "short"):
    for _count in (2, 3):
        _CHILD_COUNTS[f"{_type}{_count}"] = _count
_CHILD_COUNTS["double4"] = 4
_DATA_LIMITS = {
    "defaultValue": "default",
    "minValue": "minimum",
    "maxValue": "maximum",
}
_NUMBERS_ONLY = (
    "Flags '-defaultValue','-minValue','-maxValue','-softMinValue', "
    "and '-softMaxValue' are only valid for numeric attributes."
)


def _check_types(flags: dict[str, Any]) -> None:
    """Refuse the flags of a type Maya takes with no other."""
    if "dataType" not in flags:
        return
    if "attributeType" in flags:
        raise RuntimeError("Cannot specify both an attribute type and a data type.")
    if "numberOfChildren" in flags:
        raise RuntimeError(
            "The child count flag cannot be used with the data type flag."
        )
    for flag, limit in _DATA_LIMITS.items():
        if flag in flags:
            raise RuntimeError(
                f"Cannot give a {limit} value when attribute's data type is specified."
            )


def _kind_asked(flags: dict[str, Any]) -> str:
    """The `attributeType` of a new attribute, empty for one of data, once its
    names and its type are ones Maya takes."""
    if "indexMatters" in flags and not flags.get("multi"):
        raise RuntimeError("IndexMatters applies only to multi-attributes.")
    if "longName" not in flags and "shortName" not in flags:
        raise RuntimeError(
            "New attribute needs either a long (-ln) or short (-sn) attribute name."
        )
    for flag, what in (("longName", "Long"), ("shortName", "Short")):
        given = str(flags.get(flag, "x"))
        if not _NAME.fullmatch(given):
            raise RuntimeError(f"{what} name '{given}' contains invalid characters.")
    _check_types(flags)
    if "dataType" in flags:
        if flags["dataType"] not in DT_TAGS:
            raise RuntimeError(
                "Type specified for new attribute's data type is unknown."
            )
        return ""
    kind = str(flags.get("attributeType", "double"))
    if kind not in AT_CODES:
        raise RuntimeError("Type specified for new attribute is unknown.")
    count = flags.get("numberOfChildren")
    if kind not in _CHILD_COUNTS:
        if count is not None:
            raise RuntimeError(
                "The child count flag can only be used with an attribute of "
                "compound type."
            )
    elif count is None:
        if kind == "compound":
            raise RuntimeError(
                "Must specify number of children on compound attributes."
            )
    elif count != (_CHILD_COUNTS[kind] or max(count, 1)):
        raise RuntimeError("Specified wrong number of children for this attribute.")
    return kind


def _asked(flags: dict[str, Any]) -> dict[str, Any]:
    """The flags of a new attribute that tell something of it. An empty name
    is none, and the limits `hasMinValue` and others tell of are those
    given."""
    kept = {}
    for flag, value in flags.items():
        if flag in _HAS_LIMITS or flag == "exists":
            continue
        if flag == "shortName" and not value:
            continue
        if flag == "dataType":
            if len(several(value)) > 1:
                raise NotImplementedError("addAttr of several data types")
            value = several(value)[0]
        kept[flag] = value
    if kept.get("longName") == "":
        del kept["longName"]
        if "shortName" not in kept:
            raise NotImplementedError("addAttr of an attribute with no name")
    return kept


def _out_of_range(number: float) -> None:
    log.warning(
        "Specified default value '%g' is out of the range of minValue and "
        "maxValue; defaultValue ignored.",
        number,
    )


def _new_attr(flags: dict[str, Any], proxy: bool = False) -> Attr:
    """The attribute `addAttr` makes of its flags, with what Maya adds to
    them: limits for the kinds that have their own, no storage for a
    message, no reading of a multi whose indices do not matter."""
    values: dict[str, list[str]] = {}
    if "enumName" in flags:
        flags = dict(flags, enumName=_enum_text(str(flags["enumName"])))
        if not flags["enumName"]:
            del flags["enumName"]
    for flag in _ADD_TEXTS:
        if flag in flags:
            values[_ADD_SHORT[flag]] = [str(flags[flag])]
    for flag in _ADD_STATES:
        if flag in flags:
            values[_ADD_SHORT[flag]] = ["true" if flags[flag] else "false"]
    if proxy:
        values["-uap"] = ["true"]
    if "category" in flags:
        values["-ct"] = strings((flags["category"],))
    kind = _kind_asked(flags)
    numbers: dict[str, float] = {}
    for flag in _ADD_NUMBERS:
        if flag in flags:
            numbers[flag] = float(flags[flag])
    low, high = numbers.get("minValue"), numbers.get("maxValue")
    if low is not None and high is not None and low > high:
        # Maya takes limits given the wrong way round as the other way
        numbers["minValue"], numbers["maxValue"] = high, low
    limits = {"bool": (0, 1), "byte": (0, 255), "char": (0, 255)}.get(kind)
    if kind == "enum":
        # What Maya stores for an enum with no names
        limits = (1000, -1)
        if "enumName" in flags:
            fields = _enum_fields(str(flags["enumName"]))
            limits = (min(fields), max(fields))
    if limits is not None:
        numbers.setdefault("minValue", limits[0])
        numbers.setdefault("maxValue", limits[1])
    low, high = numbers.get("minValue"), numbers.get("maxValue")
    if not kind or kind in _CHILD_COUNTS or kind in _NOT_NUMBERS:
        if any(flag in numbers for flag in (*_DATA_LIMITS, *_ADD_LIMITS)):
            log.warning(_NUMBERS_ONLY)
    elif "defaultValue" in numbers:
        given = numbers["defaultValue"]
        if (low is not None and given < low) or (high is not None and given > high):
            _out_of_range(given)
    if kind == "enum":
        # Zero stands for a default out of the limits, itself in them or not
        default = numbers.pop("defaultValue", 0.0)
        if default and numbers["minValue"] <= default <= numbers["maxValue"]:
            numbers["defaultValue"] = default
    elif low is None or high is None or low <= high:
        # A default out of the limits, the one given or zero, gives way to
        # the minimum, or to the maximum when there is none
        default = numbers.pop("defaultValue", 0.0)
        for chosen in (default, 0.0):
            default = chosen
            if (low is not None and default < low) or (
                high is not None and default > high
            ):
                default = low if low is not None else high
            else:
                break
        if default:
            numbers["defaultValue"] = default
    if kind in ("byte", "char"):
        # Maya keeps the limits of the kind once the default is within the
        # limits given
        if not 0 <= numbers.get("defaultValue", 0.0) <= 255:
            # Maya gives that default, then reads it back as zero
            raise NotImplementedError(
                f"addAttr of a {kind} with a default past 0 to 255"
            )
        numbers["minValue"], numbers["maxValue"] = 0.0, 255.0
    for flag, number in numbers.items():
        values[_ADD_SHORT[flag]] = [number_literal(number)]
    if kind == "message":
        values.setdefault("-s", ["false"])
    if flags.get("indexMatters") is False:
        values.setdefault("-r", ["false"])
    if flags.get("writable", True):
        values.setdefault("-ci", ["true"])
    return attr_from_addattr(AddAttr.of(values))


def _refusal(
    node: Node, path: str, attr: Attr, pending: dict[tuple[int, str], Compound]
) -> str | None:
    """Why `addAttr` leaves the node out, None when the node takes the attribute."""
    if attr.parent is not None:
        parent = pending.get((id(node), attr.parent))
        if parent is None or len(parent.children) >= parent.attr.children:
            if parent is not None or _is_full(node, attr.parent):
                return "Too many children on this compound."
            if maya_year(node.scene.version) < 2025:
                return "Parent attribute was not found."
            return _NO_ITEM
    for name in (attr.long_name, attr.short_name):
        if has_attribute(node, name) or (id(node), name) in pending:
            log.warning(
                "Name '%s' of new attribute clashes with an existing attribute "
                "of node '%s'.",
                attr.long_name,
                path,
            )
            return _NO_ITEM
    return None


def _is_full(node: Node, name: str) -> bool:
    """Whether an attribute the file adds is a compound, which has all its
    children."""
    if not has_attribute(node, name):
        return False
    attr = node._added_attr(node._short_name(name))
    return attr is not None and attr.has(COMPOUND)


def _takers(names: Names, args: tuple[Any, ...]) -> list[tuple[Node, str]]:
    """The nodes `addAttr` is given, plugs and components left out."""
    words = strings(args)
    if not words:
        raise RuntimeError(_NONE_TO_ADD_TO)
    nodes = []
    for word in words:
        if "." not in word:
            nodes.append(names.one(word))
            continue
        found, parts = plug_owners(names, word)
        attribute = word.partition(".")[2]
        for node, path in found:
            shown = attribute.replace("vtx[", "pnts[")
            if not parts:
                shown = _long_plug(node, unaliased(node, attribute))
            plug = f"{names.name(node, path)}.{shown}"
            log.warning("Cannot add attributes to components.  '%s' ignored.", plug)
    return nodes


def add_attr(
    scene: Scene,
    names: Names,
    pending: dict[tuple[int, str], Compound],
    args: tuple[Any, ...],
    flags: dict[str, Any],
    proxy: bool = False,
) -> list[Node]:
    """Returns the nodes that took the attribute."""
    check_flags("addAttr", flags, (*_ADD_FLAGS, *_HAS_LIMITS, "exists"))
    nodes = _takers(names, args)
    attr = _new_attr(_asked(flags), proxy)
    if len({id(node) for node, _ in nodes}) < len(nodes):
        # Maya 2022 adds the attribute twice to a node named twice
        raise RuntimeError(COMMAND_ERROR)
    taken: list[Node] = []
    refusals = []
    locks = []
    for node, path in nodes:
        # An alias can be given to a plug of a locked node
        if node.locked and attr.long_name != "attributeAliasList":
            locks.append(f"'{path}' is locked so attributes may not be added to it.")
            continue
        refusal = _refusal(node, path, attr, pending)
        if refusal is None:
            taken.append(node)
        else:
            refusals.append(refusal)
    if not taken:
        # Maya leaves out the nodes it refuses, and fails when none is left
        problem = refusals[0] if refusals else _NO_ITEM
        if maya_year(names.scene.version) > 2022:
            raise RuntimeError("\n".join([*locks, problem]))
        for lock in locks:
            log.warning(lock)
        raise RuntimeError(problem)
    for node in taken:
        parent = None
        if attr.parent is not None:
            parent = pending[(id(node), attr.parent)]
        added: Attr | Compound = attr
        if attr.has(COMPOUND):
            added = pending[(id(node), attr.long_name)] = Compound(attr, parent)
        if parent is not None:
            parent.children.append(added)
        top = parent if parent is not None else added
        while isinstance(top, Compound) and top.parent is not None:
            top = top.parent
        if not isinstance(top, Compound):
            scene._add_attributes(node, [attr])
        elif top.complete():
            attrs = top.attrs()
            for made in attrs:
                pending.pop((id(node), made.long_name), None)
            scene._add_attributes(node, attrs)
    return taken


# The limits a proxy takes from the plug it stands for, by `addAttr` flag
_PROXY_LIMITS = {
    "hasMinValue": "minValue",
    "hasMaxValue": "maxValue",
    "hasSoftMinValue": "softMinValue",
    "hasSoftMaxValue": "softMaxValue",
}


def add_proxy(
    scene: Scene,
    names: Names,
    wiring: Wiring,
    pending: dict[tuple[int, str], Compound],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    """`addAttr -proxy`. An attribute with the type, default, limits and
    enum names of the plug named, which that plug then drives. Maya gives
    and takes the values of the plug through it."""
    check_flags("addAttr", flags, ("proxy", "longName", "shortName", "keyable"))
    plug = str(flags["proxy"])
    node_name, _, attribute = plug.partition(".")
    if not names.find(node_name):
        raise RuntimeError(COMMAND_ERROR)
    node, _ = names.one(node_name)
    if not attribute or not has_attribute(node, attribute):
        raise RuntimeError(
            f"The {node.type} '{node_name}' has no '{attribute}' attribute."
        )
    stood = node.attr(attribute)
    spec = stood.spec
    if spec is None or spec.children or stood._is_array():
        # Maya cannot read back the proxy of a compound it writes
        raise NotImplementedError(f"addAttr with a proxy of {plug}")
    if not stood._is_numeric():
        raise NotImplementedError(f"addAttr with a proxy of {plug}, no number")
    made: dict[str, Any] = {}
    for flag in ("longName", "shortName"):
        if flag in flags:
            made[flag] = flags[flag]
    made["keyable"] = bool(flags.get("keyable", True))
    made["attributeType"] = get_attr(wiring, (plug,), {"type": True})
    if node._added_attr(spec.short_name) is not None:
        for has, limit in _PROXY_LIMITS.items():
            if query_attr(names, (plug,), {has: True}):
                made[limit] = query_attr(names, (plug,), {limit: True})
        default = query_attr(names, (plug,), {"defaultValue": True})
        if default:
            made["defaultValue"] = default
        fields = query_attr(names, (plug,), {"enumName": True})
        if fields:
            made["enumName"] = fields
    elif spec.kind == "enum" or any(
        number is not None for number in _own_limits(stood).values()
    ):
        # The limits and names of an attribute of the node type
        raise NotImplementedError(f"addAttr with a proxy of {plug}")
    else:
        defaults = default_values(stood)
        if defaults is not None and defaults[0]:
            if spec.kind in ("linear", "angle", "time"):
                raise NotImplementedError(f"addAttr with a proxy of {plug}")
            made["defaultValue"] = defaults[0]
    name = made.get("longName", made.get("shortName"))
    for taken in add_attr(scene, names, pending, args, made, True):
        connect_attr(scene, wiring, (plug, f"{names.name(taken)}.{name}"), {})


_NOT_NUMBERS = frozenset(("message", "matrix", "fltMatrix"))
# Answers of `addAttr -query` that read one state of the `ATTR`
_ADD_STATE_BITS = {
    "keyable": sc.KEYABLE,
    "hidden": sc.HIDDEN,
    "storable": sc.STORABLE,
    "readable": sc.READABLE,
    "writable": sc.WRITABLE,
    "usedAsColor": sc.USED_AS_COLOR,
    "usedAsFilename": sc.USED_AS_FILENAME,
    "usedAsProxy": sc.USED_AS_PROXY,
    "multi": sc.MULTI,
    "cachedInternally": sc.CACHED_INTERNALLY,
    "internalSet": sc.INTERNAL_SET,
}
_ADD_LIMITS = {
    "minValue": ("minimum", sc.MINIMUM),
    "maxValue": ("maximum", sc.MAXIMUM),
    "softMinValue": ("soft_minimum", sc.SOFT_MINIMUM),
    "softMaxValue": ("soft_maximum", sc.SOFT_MAXIMUM),
}
_HAS_LIMITS = {
    "hasMinValue": sc.MINIMUM,
    "hasMaxValue": sc.MAXIMUM,
    "hasSoftMinValue": sc.SOFT_MINIMUM,
    "hasSoftMaxValue": sc.SOFT_MAXIMUM,
}
# Answers of `addAttr -query` that read one field of the `ATTR`
_ADD_FIELDS = {
    "longName": "long_name",
    "shortName": "short_name",
    "enumName": "enum_names",
    "disconnectBehaviour": "disconnect_behaviour",
}
# What `addAttr -edit` takes, measured in Maya 2022 and 2025
_EDITABLE = (
    "niceName",
    "enumName",
    "defaultValue",
    "hasMinValue",
    "hasMaxValue",
    "category",
    *_ADD_LIMITS,
)
_UNEDITABLE = "The 'addAttr' command does not support editing this flag."
# What `addAttr -query` answers, the first of these when several are asked
_ADD_ASKED = (
    "exists",
    "hasMinValue",
    "minValue",
    "hasMaxValue",
    "maxValue",
    "hasSoftMinValue",
    "softMinValue",
    "hasSoftMaxValue",
    "softMaxValue",
    "longName",
    "shortName",
    "niceName",
    "binaryTag",
    "attributeType",
    "dataType",
    "defaultValue",
    "multi",
    "indexMatters",
    "cachedInternally",
    "internalSet",
    "numberOfChildren",
    "hidden",
    "usedAsColor",
    "usedAsFilename",
    "storable",
    "readable",
    "writable",
    "disconnectBehaviour",
    "keyable",
    "enumName",
    "category",
    "usedAsProxy",
    "parent",
)


def _added_of(names: Names, args: tuple[Any, ...]) -> tuple[Node, str, Attr | None]:
    """The node a plug of `addAttr -query` or `-edit` names, the attribute's
    name, empty for a node named alone, and its `ATTR`, None for an
    attribute of the node type."""
    words = strings(args)
    if not words:
        raise RuntimeError(_NONE_TO_ADD_TO)
    name = words[0]
    if len(words) > 1:
        log.warning("Multiple objects selected.  Querying or editing '%s' only.", name)
    node_name, dot, attribute = name.partition(".")
    if not dot:
        return names.one(node_name)[0], "", None
    check_plug(name)
    node, _ = names.one(node_name)
    if not has_attribute(node, attribute):
        attribute = unaliased(node, attribute)
    if attribute.endswith("]") and "." not in attribute:
        # An element stands for its multi
        attribute = attribute.partition("[")[0]
    if "." in attribute:
        leaf = attribute.rpartition(".")[2].partition("[")[0]
        if has_attribute(node, leaf) and not _is_added(node, leaf):
            # Maya answers for some paths of the node type, raises for others
            raise NotImplementedError(f"addAttr of the path {name}")
        raise ValueError(f"No object matches name: {name}")
    if not has_attribute(node, attribute):
        raise ValueError(f"No object matches name: {name}")
    short = node._short_name(attribute)
    return node, attribute, node._added_attr(short)


def _is_added(node: Node, name: str) -> bool:
    short = node._short_name(name)
    return node._added(short) is not None


def _type_names(attr: Attr) -> tuple[str, list[str]]:
    """The `attributeType` and the `dataType` answers of an `ATTR`."""
    if attr.code == b"aTYP":
        if attr.blocks not in DT_NAMES:
            raise NotImplementedError(
                f"addAttr of a plugin data type, {attr.long_name}"
            )
        return "typed", [DT_NAMES[attr.blocks]]
    if attr.code not in AT_NAMES:
        raise NotImplementedError(f"addAttr of an unknown type, {attr.long_name}")
    at = AT_NAMES[attr.code]
    if at == "compound":
        return at, ["TdataCompound"]
    if attr.has(COMPOUND):
        # The types it also takes, in the order Maya stores and gives them
        found = []
        for start in range(4, len(attr.blocks), 4):
            tag = attr.blocks[start : start + 4]
            if tag not in TAG_TYPES:
                raise NotImplementedError(f"addAttr of {attr.long_name}, of {tag!r}")
            found.append(TAG_TYPES[tag])
        return at, found or [at]
    if at in _NOT_NUMBERS:
        return at, [at]
    return at, ["time", "TdataNumeric"] if at == "time" else ["TdataNumeric"]


def query_attr(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    """`addAttr -query`. Numbers are in centimetres, radians and seconds."""
    check_flags("addAttr", flags, (*_ADD_FLAGS, *_ADD_ASKED))
    _check_types(flags)
    flag = "longName"
    for asked in _ADD_ASKED:
        if asked in flags:
            flag = asked
            break
    _, attribute, attr = _added_of(names, args)
    if attr is None:
        # Maya tells nothing of an attribute of the node type
        return False if flag == "exists" else None
    at, data_types = _type_names(attr)
    numeric = data_types[-1] == "TdataNumeric"
    if flag == "exists":
        return True
    if flag == "enumName" and attr.enum_names is None:
        named = at == "enum" and maya_year(names.scene.version) > 2022
        return "" if named else None
    if flag in _ADD_FIELDS:
        return getattr(attr, _ADD_FIELDS[flag])
    if flag == "niceName":
        return attr.nice_name or ""
    if flag == "binaryTag":
        return ""
    if flag == "attributeType":
        return at
    if flag == "dataType":
        return data_types
    if flag == "defaultValue":
        return float(attr.default or 0) if numeric else None
    if flag in _ADD_LIMITS:
        field, bit = _ADD_LIMITS[flag]
        return getattr(attr, field) if attr.has(bit) else None
    if flag in _HAS_LIMITS:
        return attr.has(_HAS_LIMITS[flag]) if numeric else None
    if flag in _ADD_STATE_BITS:
        return attr.has(_ADD_STATE_BITS[flag])
    if flag == "indexMatters":
        return not attr.has(sc.INDEX_MATTERS_OFF)
    if flag == "numberOfChildren":
        return attr.children if attr.has(COMPOUND) else None
    if flag == "parent":
        # A top attribute is its own parent
        return attr.parent or attr.long_name
    if flag == "category":
        return list(attr.categories) or None
    raise NotImplementedError(f"addAttr query {flag}")


def _with(attr: Attr, bit: tuple[int, int], on: bool) -> bytes:
    """The flag bytes of `attr` with one bit set or cleared."""
    flags = bytearray(attr.flags)
    if on:
        flags[bit[0]] |= bit[1]
    else:
        flags[bit[0]] &= ~bit[1] & 0xFF
    return bytes(flags)


def _enum_text(text: str) -> str:
    """Enum names as Maya stores them, in the order of their values, a value
    left out where it follows the one before, `on=5:off=0` as `off:on=5`."""
    parts = []
    expected = 0
    for value, name in sorted(_enum_fields(text).items()):
        parts.append(name if value == expected else f"{name}={value}")
        expected = value + 1
    return ":".join(parts)


def _limits_kept(attr: Attr, flags: dict[str, Any]) -> dict[str, Any]:
    """The flags of `addAttr -edit` without the limit Maya ignores, one past
    the other limit of the attribute. Two that cross are swapped."""
    low, high = flags.get("minValue"), flags.get("maxValue")
    if low is not None and high is not None:
        if float(low) > float(high):
            return dict(flags, minValue=high, maxValue=low)
        return flags
    dropped = None
    if low is not None and attr.has(sc.MAXIMUM):
        other = float(attr.maximum or 0)
        if float(low) > other:
            dropped = "minValue"
            log.warning(
                "Specified minValue '%g' is larger than attribute's maxValue "
                "'%g'; minValue ignored.",
                float(low),
                other,
            )
    if high is not None and attr.has(sc.MINIMUM):
        other = float(attr.minimum or 0)
        if float(high) < other:
            dropped = "maxValue"
            log.warning(
                "Specified maxValue '%g' is less than attribute's minValue "
                "'%g'; maxValue ignored.",
                float(high),
                other,
            )
    return {name: value for name, value in flags.items() if name != dropped}


def edit_attr(
    scene: Scene, names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    """`addAttr -edit` of an attribute the file adds. Numbers are in
    centimetres, radians and seconds."""
    check_flags("addAttr", flags, (*_ADD_FLAGS, *_HAS_LIMITS))
    node, attribute, attr = _added_of(names, args)
    if not attribute:
        raise RuntimeError("Attribute not found/supplied")
    if "indexMatters" in flags:
        raise RuntimeError("IndexMatters applies only to multi-attributes.")
    edited = {}
    for flag, value in flags.items():
        if flag in _EDITABLE:
            edited[flag] = value
    if not edited:
        raise RuntimeError(_UNEDITABLE)
    # Maya leaves out the other flags once one it edits is given
    flags = edited
    if attr is None:
        long = long_name(node, attribute).rpartition(".")[2]
        raise RuntimeError(
            f"'{long}' is not a dynamic attribute of node '{names.name(node)}'."
        )
    if _type_names(attr)[1][-1] != "TdataNumeric":
        if "hasMinValue" in flags or "hasMaxValue" in flags:
            raise RuntimeError(_UNEDITABLE)
        # Maya takes no notice of the limits and the default of the others
        if any(flag in flags for flag in ("defaultValue", *_ADD_LIMITS)):
            log.warning(_NUMBERS_ONLY)
        kept_flags = ("niceName", "category", "enumName")
        flags = {flag: value for flag, value in flags.items() if flag in kept_flags}
    if "niceName" in flags:
        nice = str(flags["niceName"])
        attr = attr._replace(nice_name=nice, flags=_with(attr, sc.NICE_NAME, True))
    if "enumName" in flags:
        if attr.code != AT_CODES["enum"]:
            raise RuntimeError(
                "The -en/-enumName flag is only valid with attributes of type enum."
            )
        text = _enum_text(str(flags["enumName"])) if flags["enumName"] else ""
        attr = attr._replace(
            enum_names=text or None, flags=_with(attr, sc.ENUM_NAMES, bool(text))
        )
        # The limits widen to the new fields
        values = list(_enum_fields(text)) if text else []
        if attr.minimum is not None:
            attr = attr._replace(minimum=min([attr.minimum, *values]))
        if attr.maximum is not None:
            attr = attr._replace(maximum=max([attr.maximum, *values]))
    for flag, field, bit in (
        ("hasMinValue", "minimum", sc.MINIMUM),
        ("hasMaxValue", "maximum", sc.MAXIMUM),
    ):
        if flag not in flags:
            continue
        # Maya takes away a limit that is there and gives 0 to one that is
        # not, whether the flag is on or off
        given = not attr.has(bit)
        switched = _with(attr, bit, given)
        if field == "minimum":
            attr = attr._replace(minimum=0.0 if given else None, flags=switched)
        else:
            attr = attr._replace(maximum=0.0 if given else None, flags=switched)
    if "category" in flags:
        categories = list(attr.categories or ())
        for category in strings((flags["category"],)):
            if category not in categories:
                categories.append(category)
        attr = attr._replace(
            categories=tuple(categories), flags=_with(attr, sc.CATEGORIES, True)
        )
    flags = _limits_kept(attr, flags)
    default = float(attr.default or 0)
    for flag, (field, bit) in _ADD_LIMITS.items():
        if flag not in flags:
            continue
        number = float(flags[flag])
        attr = attr._replace(flags=_with(attr, bit, True))
        if field == "minimum":
            attr = attr._replace(minimum=number)
        elif field == "maximum":
            attr = attr._replace(maximum=number)
        elif field == "soft_minimum":
            attr = attr._replace(soft_minimum=number)
        else:
            attr = attr._replace(soft_maximum=number)
    low = attr.minimum if attr.has(sc.MINIMUM) else None
    high = attr.maximum if attr.has(sc.MAXIMUM) else None
    # A hard limit past the default takes the default along, the low one when
    # both are given
    if low is not None and "minValue" in flags and default < low:
        default = low
    if high is not None and "maxValue" in flags and default > high:
        default = low if low is not None and "minValue" in flags else high
    if "defaultValue" in flags:
        if attr.has(sc.MULTI):
            raise RuntimeError(
                "The default value of multi-attributes cannot be changed."
            )
        asked = float(flags["defaultValue"])
        # Maya ignores a default past the limits
        if (low is None or asked >= low) and (high is None or asked <= high):
            default = asked
        else:
            _out_of_range(asked)
    kept = []
    if default != float(attr.default or 0):
        # The plug keeps the value it had, which a file stores once it is
        # not the default
        plugs = [node.attr(attribute)]
        if attr.has(sc.MULTI):
            indices = plugs[0]._element_indices()
            plugs = [node.attr(f"{attribute}[{index}]") for index in indices]
        kept = [(plug.name, plug.value) for plug in plugs]
    flags_bytes = _with(attr, sc.DEFAULT, bool(default))
    attr = attr._replace(default=default or None, flags=flags_bytes)
    scene._edit_attribute(node, attr)
    for name, value in kept:
        node.attr(name)._write(value)


_NONE_TO_DELETE = "Found no valid items to delete the attribute from."


def _deletable(node: Node, name: str, plug: str) -> str | None:
    """Why `deleteAttr` leaves an attribute, named as `plug` in what Maya
    says, None when it takes it."""
    path = node.path
    if node.locked:
        return f"'{path}' is locked and may not have attributes deleted."
    attribute = node.attr(name)
    spec = attribute.spec
    if spec is None:
        raise NotImplementedError(f"deleteAttr of {plug}, of no known kind")
    if spec.parent is not None:
        above = long_name(node, spec.parent).rpartition(".")[2]
        return f"Cannot delete child '{plug}' of compound attribute '{above}'."
    if node._added(spec.short_name) is None:
        return f"Cannot delete static attribute '{plug}' from node '{node.name}'."
    return None


def delete_attr(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> list[str] | None:
    """Delete attributes the file adds. With `query`, those the node has."""
    check_flags("deleteAttr", flags, ("attribute", "query"))
    names = wiring.names
    asked = flags.get("attribute")
    words = []
    for word in strings(spread(names, args)):
        node_name, _, name = word.partition(".")
        holders = having(names, node_name, name)
        if len(holders) > 1:
            # A plug several nodes of one name have goes from each
            words += [f"{names.name(node, path)}.{name}" for node, path in holders]
        else:
            words.append(word)
    if not words:
        raise RuntimeError("Attribute cannot be deleted; no node(s) selected.")
    for word in words:
        if "." in word and plug_owners(names, word)[1]:
            raise RuntimeError(_NONE_TO_DELETE)
    if flags.get("query"):
        if len(words) > 1:
            raise RuntimeError("Only one object allowed for a query.")
        node_name, dot, name = words[0].partition(".")
        node, _ = names.one(node_name)
        if dot and has_attribute(node, name):
            plug = f"{names.name(node)}.{long_name(node, name)}"
            reason = _deletable(node, name, plug)
            if reason is not None:
                raise RuntimeError(f"{reason}\n{_NONE_TO_DELETE}")
        return list(node._added_names) or None
    going: list[tuple[Node, Attribute]] = []
    refused = []
    for text in words:
        node_name, dot, name = text.partition(".")
        node, _ = owner(names, node_name, name)
        if asked is not None:
            if dot:
                log.warning(
                    "Cannot use -at and select full attribute name.  Ignoring '%s'.",
                    text,
                )
            name = plug = str(asked)
            if "[" in name or not has_attribute(node, name):
                raise RuntimeError(
                    f"Node '{node.name}' does not have attribute '{name}'."
                )
        elif not dot:
            raise RuntimeError("Must specify attribute to be deleted.")
        else:
            # An element stands for its multi
            name = name.partition("[")[0] if name.endswith("]") else name
            name = unaliased(node, name)
            if not has_attribute(node, name):
                raise ValueError(f"No object matches name: {text}")
            plug = f"{names.name(node)}.{long_name(node, name)}"
        attribute = node.attr(name)
        reason = _deletable(node, name, plug)
        if reason is None and locked(wiring, attribute):
            reason = f"'{plug}' is locked and may not be removed."
        if reason is not None:
            refused.append(reason)
        elif not any(n is node and a._path == attribute._path for n, a in going):
            going.append((node, attribute))
    if refused:
        # Maya deletes none when it refuses one
        last = "" if going or asked is not None else f"\n{_NONE_TO_DELETE}"
        if last and "is locked and may not have" in refused[0]:
            if maya_year(scene.version) == 2022:
                log.warning(refused[0])
                raise RuntimeError(_NONE_TO_DELETE)
        raise RuntimeError(refused[0] + last)
    for node, attribute in going:
        _links(wiring, node, attribute)
    for node, attribute in going:
        drop_attribute(scene, wiring, node, attribute)
    return None


def _links(
    wiring: Wiring, node: Node, attribute: Attribute
) -> list[tuple[int, Attribute, bool]]:
    """The connections of an attribute and of what is under it, by place,
    with the plug each drives and whether that is the attribute's. Refused
    for one into a locked plug, which would stay."""
    cut = []
    for position, source, destination in wiring.entries(node):
        ends = []
        for plug in (source, destination):
            held = plug.node.attr(instanced(plug))
            ends.append(plug.node is node and held._path[0][0] == attribute._path[0][0])
        if not any(ends):
            continue
        driven = destination.node.attr(instanced(destination))
        if not ends[1] and driven.locked:
            raise RuntimeError(
                f"Connection not made: '{wiring.name(source)}' -> "
                f"'{wiring.name(destination)}'.  Destination is locked."
            )
        cut.append((position, driven, ends[1]))
    return cut


def drop_attribute(
    scene: Scene, wiring: Wiring, node: Node, attribute: Attribute
) -> None:
    """Remove an attribute a node's file adds, with its connections."""
    for position, driven, own in _links(wiring, node, attribute):
        # The plug that goes has no value to keep
        _unwire(scene, wiring, position, driven, keep=not own)
    scene._remove_attribute(node, attribute)
