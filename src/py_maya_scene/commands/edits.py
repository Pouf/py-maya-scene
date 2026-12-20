"""Commands that edit what a file holds, `setAttr`, `rename`, `lockNode`,
`fileInfo`, `connectAttr`, `disconnectAttr`, `addAttr` and `deleteAttr`."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from ..attribute_paths import path_name
from ..binary.scene_chunks import COMPOUND
from ..data.command_flags import COMMAND_FLAGS
from ..data.node_types import DEFAULT_NODES
from ..mel import number_literal, quote
from ..models.rename import _check_free
from ..resolvers.attribute_specs import INT_KINDS, NUMBER_KINDS
from ..resolvers.default_nodes import STARTUP_NODES
from ..storage.ma import AT_CODES, DT_TAGS, AddAttr, attr_from_addattr
from ..units import round_half_away, scene_value
from .attributes import (
    _ANY_KINDS,
    _child,
    _details,
    _drivers,
    _enum_fields,
    _limits,
    _plug,
    _resolved,
)
from .connections import Plug, instanced
from .flags import check_flags, strings
from .nodes import has_attribute, having, is_a, long_name
from .scenes import namespaces

if TYPE_CHECKING:
    from ..binary.scene_chunks import Attr
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Wiring
    from .names import Names

_LOCKED = "setAttr: The attribute '{}' is locked or connected and cannot be modified."
# `setAttr -type` names that spell numbers, which need no type
_NUMBER_TYPES = frozenset(
    (
        "short2 short3 long2 long3 int32Array float2 float3 double2 double3 double4"
    ).split()
)
_SET_FLAGS = ("lock", "keyable", "channelBox", "type", "clamp")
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
    """The value `setAttr` gives a number or a compound of numbers. Maya
    reads one number per child and leaves out what comes after."""
    spec = attribute.spec
    assert spec is not None  # the caller found the attribute numeric
    plugs = _numbers_of(attribute)
    assert plugs is not None  # the caller found the attribute numeric
    found = []
    for position, plug in enumerate(plugs):
        given = values[position] if position < len(values) else ""
        if not _is_number(given):
            raise RuntimeError(
                f"setAttr: Error reading data element number {position + 1}: {given}"
            )
        found.append(_number(plug, name, given, clamp))
    return found[0] if spec.kind in NUMBER_KINDS else tuple(found)


def _data(
    attribute: Attribute, name: str, values: tuple[Any, ...], type_name: str
) -> Any:
    """The value `setAttr -type` gives an attribute of data."""
    assert attribute.spec is not None  # the caller read its kind
    kind = attribute.spec.kind
    if type_name != kind:
        raise RuntimeError(
            f"setAttr: The attribute '{name}' does not accept data of type '{type_name}'."
        )
    if kind == "string":
        value = values[0]
        if (
            isinstance(value, float)
            or not _is_number(value)
            and not isinstance(value, str)
        ):
            raise NotImplementedError("setAttr of a string from another kind of value")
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
    node = attribute.node
    if node.name == "defaultLayer" and STARTUP_NODES["defaultLayer"] == node.type:
        if spec.short_name in _LAYER_KEPT:
            # Maya keeps how the default display layer shows
            raise RuntimeError("Maya command error")
        if spec.short_name not in _LAYER_SET:
            raise NotImplementedError(f"setAttr on {name}, of the default layer")
    if attribute._is_array():
        raise RuntimeError(
            f"setAttr: The attribute '{name}' is a multi. Its values must be set individually."
        )
    for _, source in _drivers(wiring, attribute):
        if is_a(source.node, "animCurve"):
            # Maya keeps the value until it reads the curve again
            raise NotImplementedError(f"setAttr on {name}, which is animated")
        raise RuntimeError(_LOCKED.format(name))
    if attribute.locked:
        raise RuntimeError(_LOCKED.format(name))
    if not spec.storable and attribute._is_numeric():
        # Maya takes the number and computes the plug again
        raise NotImplementedError(f"setAttr on {name}, which Maya computes")
    type_name = flags.get("type")
    if attribute._is_numeric():
        if type_name is not None and type_name not in _NUMBER_TYPES:
            raise RuntimeError(
                f"setAttr: The attribute '{name}' does not accept data of type '{type_name}'."
            )
        value = _numbers(attribute, name, values, bool(flags.get("clamp")))
    elif type_name is None:
        raise RuntimeError(
            f"setAttr: '{name}' is not a simple numeric attribute.  Its values "
            "must be set with a -type flag."
        )
    else:
        value = _data(attribute, name, values, type_name)
    try:
        attribute._write(value)
    except ValueError as error:
        raise RuntimeError(f"setAttr: {error}") from None


def set_attr(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("setAttr", flags, _SET_FLAGS)
    if not args or not isinstance(args[0], str):
        raise TypeError("setAttr takes the name of a plug first")
    name, values = args[0], args[1:]
    if "." not in name:
        raise RuntimeError("setAttr: No attribute was specified.")
    try:
        attribute = _plug(wiring.names, name)
    except ValueError as error:
        raise RuntimeError(f"setAttr: {error}") from None
    except TypeError:
        raise RuntimeError(f"setAttr: Invalid object name: {name}") from None
    if "lock" in flags and attribute.node.locked:
        # Maya then sets no value either
        raise RuntimeError(
            f"Attribute '{name}' is from a locked node, so it cannot be locked."
        )
    if values:
        _set_value(wiring, attribute, name, values, flags)
    try:
        if "lock" in flags:
            attribute.locked = bool(flags["lock"])
        # The channel box wins when both are asked
        if "keyable" in flags:
            attribute.keyable = bool(flags["keyable"])
        if "channelBox" in flags:
            attribute.channel_box = bool(flags["channelBox"])
    except ValueError as error:
        raise RuntimeError(f"setAttr: {error}") from None


def _free_name(scene: Scene, node: Node, name: str) -> str:
    """`name`, or the name Maya gives in its place when a node has it, with
    the next free number at its end."""
    taken = scene._names()
    stem = name.rstrip("0123456789")
    number = int(name[len(stem) :] or 0)
    while True:
        try:
            _check_free(taken, node, name)
        except ValueError:
            number += 1
            name = f"{stem}{number}"
        else:
            return name


def legal_name(text: str) -> str:
    """The name Maya makes of the one a command is given. A character names
    cannot have becomes `_` and digits at the start go."""
    namespace, _, name = text.lstrip("|").rpartition(":")
    name = re.sub(r"[^A-Za-z0-9_]", "_", name).lstrip("0123456789")
    if not name:
        raise RuntimeError("New name has no legal characters.")
    namespace = namespace.strip(":")
    return f"{namespace}:{name}" if namespace else name


def _new_name(names: Names, text: str) -> str:
    """The name Maya makes of the one `rename` is given, without a namespace
    the scene lacks."""
    name = legal_name(text)
    namespace, _, short = name.rpartition(":")
    if namespace and namespace not in namespaces(names):
        return short
    return name


def rename(
    scene: Scene, names: Names, args: tuple[Any, ...], flags: dict[str, Any]
) -> Node:
    """The node renamed."""
    check_flags("rename", flags, ("ignoreShape",))
    words = strings(args)
    if len(words) != 2:
        raise RuntimeError("No valid object to rename was specified.")
    try:
        node, _ = names.one(words[0])
    except (ValueError, TypeError):
        raise RuntimeError(f"Invalid path '{words[0]}'.") from None
    if node.is_default or DEFAULT_NODES.get(node.name) == node.type:
        # A node Maya makes in every scene
        raise RuntimeError("Cannot rename a read only node.")
    if node.locked:
        raise RuntimeError("Cannot rename a locked node.")
    name = _new_name(names, words[1])
    if name != node.name:
        node.rename(_free_name(scene, node, name), shapes=not flags.get("ignoreShape"))
    return node


def lock_node(names: Names, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("lockNode", flags, ("lock",))
    words = strings(args)
    if not words:
        raise RuntimeError(
            "You must either select the affected nodes or specify them on the command line."
        )
    nodes = []
    for word in words:
        nodes += [node for node, _ in names.pick(word)]
    for node in nodes:
        node.locked = bool(flags.get("lock", True))


def file_info(scene: Scene, args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    check_flags("fileInfo", flags, ("remove",))
    if "remove" in flags:
        scene.remove_file_info(flags["remove"])
        return
    if len(args) != 2 or not all(isinstance(word, str) for word in args):
        raise RuntimeError("fileInfo expects 2 strings: a keyword and a value")
    # Maya stores the value as a MEL string literal reads it
    scene.set_file_info(args[0], quote(args[1])[1:-1])


def _unit(kind: str) -> str:
    """The unit a kind of number is counted in, none for a plain number."""
    if kind in ("linear", "flinear"):
        return "linear"
    if kind in ("angle", "fangle"):
        return "angle"
    return "time" if kind == "time" else ""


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


def _check_kinds(
    scene: Scene, source: Attribute, destination: Attribute, refused: str
) -> None:
    """Refuse the connections Maya refuses for the kinds of their ends, and
    those that need a node between them."""
    given, taken = source.spec, destination.spec
    if given is None or taken is None:
        raise NotImplementedError("connectAttr on a plug of no known kind")
    if not _details(source).readable or not _details(destination).writable:
        raise RuntimeError(refused)
    if given.kind in _ANY_KINDS or taken.kind in _ANY_KINDS:
        return
    numbers, others = _numbers_of(source), _numbers_of(destination)
    if numbers is not None and taken.kind == "message":
        # Maya connects a number to a message it can write
        return
    if numbers is None and others is None:
        if given.kind != taken.kind or given.kind in ("compound", "data"):
            raise NotImplementedError(f"connectAttr from {given.kind} to {taken.kind}")
        return
    if numbers is None or others is None or len(numbers) < len(others):
        if given.kind == "message":
            # Maya connects it, and the number keeps its value
            raise NotImplementedError("connectAttr from a message to a number")
        raise RuntimeError(refused)
    if len(numbers) != len(others):
        raise NotImplementedError("connectAttr from a compound to a number")
    for number, other in zip(numbers, others):
        assert number.spec is not None and other.spec is not None  # numbers have one
        if _converted(scene, number.spec.kind, other.spec.kind):
            raise NotImplementedError(
                "connectAttr between units, which needs a unitConversion node"
            )


def connect_attr(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> str:
    check_flags("connectAttr", flags, ("force", "nextAvailable", "lock"))
    if len(args) != 2:
        raise RuntimeError("connectAttr takes a source and a destination")
    plug, source = _end(wiring, args[0], "source")
    other, destination = _end(wiring, args[1], "destination")
    if source.node is destination.node and source._path == destination._path:
        raise RuntimeError(f"Cannot connect attribute '{args[1]}' to itself.")
    next_available = bool(flags.get("nextAvailable"))
    refused = f"The attribute '{args[0]}' cannot be connected to '{args[1]}'."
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
            raise RuntimeError(refused)
        if not _details(destination).indexless:
            raise RuntimeError("Maya command error")
    elif next_available:
        raise NotImplementedError("connectAttr -nextAvailable to one plug")
    _check_kinds(scene, source, destination, refused)
    if destination.locked:
        raise RuntimeError(
            f"The attribute '{args[1]}' is locked and cannot be connected."
        )
    told = f"Connected {_told(source)} to {_told(destination)}."
    replaced = None
    for position, driver, driven in wiring.entries(destination.node):
        if next_available or driven.node is not destination.node:
            continue
        if destination.node.attr(instanced(driven))._path != destination._path:
            continue
        if wiring.same(driver, plug):
            if not flags.get("force"):
                raise RuntimeError("Maya command error")
            return told
        if not flags.get("force"):
            raise RuntimeError(
                f"'{args[1]}' already has an incoming connection from "
                f"'{wiring.name(driver)}'."
            )
        replaced = position
    if replaced is not None:
        record = wiring.record(replaced)
        if record is None or wiring.links[replaced][0].node.type == "unitConversion":
            # A connection no file holds, or a node Maya deletes with it
            raise NotImplementedError(f"connectAttr -force over what drives {args[1]}")
        scene._disconnect_all([record])
        wiring.drop(replaced)
    stored, end = _stored(plug, source), _stored(other, destination)
    record = scene._connect(stored, end, next_available)
    wiring.add(stored, end, next_available, record)
    if flags.get("lock") and not next_available:
        # Maya locks nothing with `-nextAvailable`
        destination.locked = True
    return told


def _kept(wiring: Wiring, element: Attribute) -> Any:
    """The value a plug keeps once disconnected, the one its source gave,
    None for a plug that keeps none."""
    spec = element.spec
    if spec is not None and spec.kind == "other" and _drivers(wiring, element):
        # Maya keeps what the plug was passed, of no kind it can be set to
        raise NotImplementedError(f"disconnectAttr of {element}, which keeps its input")
    if spec is None or spec.kind == "message" or spec.kind in _ANY_KINDS:
        return None
    if _details(element).disconnect_behaviour != 2 or not spec.storable:
        # The element goes, or goes back to its default
        if element._exact_records():
            raise NotImplementedError(
                f"disconnectAttr of {element}, which holds a value"
            )
        return None
    if not element._is_numeric() and spec.kind != "string":
        raise NotImplementedError(
            f"disconnectAttr of {spec.kind} data, which the plug keeps"
        )
    return _resolved(wiring, element, frozenset())


def disconnect_attr(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> str:
    check_flags("disconnectAttr", flags, ("nextAvailable",))
    if len(args) != 2:
        raise RuntimeError("disconnectAttr takes a source and a destination")
    plug, source = _end(wiring, args[0], "source")
    _, destination = _end(wiring, args[1], "destination")
    # With `nextAvailable` a multi stands for its elements
    loose = bool(flags.get("nextAvailable")) and destination._is_array()
    found = None
    through = False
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
        elif driver.node.type == "unitConversion":
            for _, inner, end in wiring.entries(driver.node):
                through = through or (
                    end.node is driver.node and wiring.same(inner, plug)
                )
    if found is None:
        if through:
            raise NotImplementedError(
                "disconnectAttr through a unitConversion node, which Maya deletes"
            )
        raise RuntimeError(
            f"There is no connection from '{args[0]}' to '{args[1]}' to disconnect"
        )
    position, element = found
    if element.locked:
        raise RuntimeError(
            f"The attribute '{args[1]}' is locked and cannot be disconnected."
        )
    ends = (source.node, element.node)
    if all(STARTUP_NODES.get(end.name) == end.type for end in ends):
        # The layer managers keep their default layers
        return "Can not disconnect."
    _unwire(scene, wiring, position, element)
    return f"Disconnect {_told(source)} from {_told(element)}."


def _unwire(
    scene: Scene, wiring: Wiring, position: int, element: Attribute, keep: bool = True
) -> None:
    """Remove the connection at `position`, which drives `element`. The plug
    keeps the value its source gave, unless `keep` is off."""
    record = wiring.record(position)
    if record is None:
        raise NotImplementedError("disconnectAttr of a connection no file holds")
    kept = _kept(wiring, element) if keep else None
    scene._disconnect_all([record])
    wiring.drop(position)
    if kept is not None and not _drivers(wiring, element):
        element._write(kept)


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


def _new_attr(flags: dict[str, Any]) -> Attr:
    """The attribute `addAttr` makes of its flags, with what Maya adds to
    them: limits for the kinds that have their own, no storage for a
    message, no reading of a multi whose indices do not matter."""
    values: dict[str, list[str]] = {}
    for flag in _ADD_TEXTS:
        if flag in flags:
            values[_ADD_SHORT[flag]] = [str(flags[flag])]
    for flag in _ADD_STATES:
        if flag in flags:
            values[_ADD_SHORT[flag]] = ["true" if flags[flag] else "false"]
    if "category" in flags:
        values["-ct"] = strings((flags["category"],))
    name = flags.get("longName", flags.get("shortName"))
    if name is None:
        raise RuntimeError(
            "New attribute needs either a long (-ln) or short (-sn) attribute name."
        )
    for given in (flags.get("longName"), flags.get("shortName")):
        if given is not None and not _NAME.fullmatch(str(given)):
            raise RuntimeError(f"Long name '{given}' contains invalid characters.")
    kind = flags.get("attributeType", "double")
    known = flags["dataType"] in DT_TAGS if "dataType" in flags else kind in AT_CODES
    if not known:
        raise RuntimeError("Type specified for new attribute is unknown.")
    if "dataType" in flags:
        kind = ""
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
        limits = (1000, -1)
        if "enumName" in flags:
            fields = _enum_fields(str(flags["enumName"]))
            limits = (min(fields), max(fields))
    if limits is not None:
        numbers.setdefault("minValue", limits[0])
        numbers.setdefault("maxValue", limits[1])
    low, high = numbers.get("minValue"), numbers.get("maxValue")
    if low is None or high is None or low <= high:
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
    if node.locked:
        return f"'{path}' is locked so attributes may not be added to it.\n{_NO_ITEM}"
    if attr.parent is not None:
        parent = pending.get((id(node), attr.parent))
        if parent is None or len(parent.children) >= parent.attr.children:
            if parent is not None or has_attribute(node, attr.parent):
                return "Too many children on this compound."
            return _NO_ITEM
    for name in (attr.long_name, attr.short_name):
        if has_attribute(node, name) or (id(node), name) in pending:
            return _NO_ITEM
    return None


def add_attr(
    scene: Scene,
    names: Names,
    pending: dict[tuple[int, str], Compound],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> None:
    check_flags("addAttr", flags, _ADD_FLAGS)
    attr = _new_attr(flags)
    nodes = [names.one(name) for name in strings(args)]
    if len({id(node) for node, _ in nodes}) < len(nodes):
        # Maya 2022 adds the attribute twice to a node named twice
        raise RuntimeError("Maya command error")
    taken: list[Node] = []
    refusals = []
    for node, path in nodes:
        refusal = _refusal(node, path, attr, pending)
        if refusal is None:
            taken.append(node)
        else:
            refusals.append(refusal)
    if not taken:
        # Maya leaves out the nodes it refuses, and fails when none is left
        raise RuntimeError(refusals[0] if refusals else _NO_ITEM)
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


def delete_attr(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    check_flags("deleteAttr", flags, ("attribute",))
    plugs = strings(args)
    if "attribute" in flags:
        plugs = [
            f"{node}.{name}"
            for node in plugs
            for name in strings((flags["attribute"],))
        ]
    for text in plugs:
        node_name, _, name = text.partition(".")
        node, path = wiring.names.one(node_name)
        if not name:
            raise RuntimeError("Must specify attribute to be deleted.")
        # An element stands for its multi
        name = name.partition("[")[0] if name.endswith("]") else name
        if not has_attribute(node, name):
            raise ValueError(f"No object matches name: {text}")
        attribute = node.attr(name)
        spec = attribute.spec
        if spec is None:
            raise NotImplementedError(f"deleteAttr of {text}, of no known kind")
        added = node._added(spec.short_name)
        nothing = "Found no valid items to delete the attribute from."
        if added is None or spec.parent is not None:
            # An attribute of the node type, or the child of a compound
            raise RuntimeError(f"Cannot delete '{text}'.\n{nothing}")
        if node.locked:
            raise RuntimeError(
                f"'{path}' is locked and may not have attributes deleted.\n{nothing}"
            )
        if attribute.locked:
            raise RuntimeError(f"'{text}' is locked and may not be removed.\n{nothing}")
        if added.used_as_filename:
            raise NotImplementedError(f"deleteAttr of {text}, which holds a file name")
        cut = []
        for position, source, destination in wiring.entries(node):
            ends = []
            for plug in (source, destination):
                held = plug.node.attr(instanced(plug))
                ends.append(plug.node is node and held._path[0][0] == spec.short_name)
            if not any(ends):
                continue
            other = destination.node if ends[0] else source.node
            if other.type == "unitConversion" or is_a(other, "animCurve"):
                # Maya deletes such a node with the attribute
                raise NotImplementedError(
                    f"deleteAttr of {text}, which {other.name} serves"
                )
            driven = destination.node.attr(instanced(destination))
            if not ends[1] and driven.locked:
                raise RuntimeError(
                    f"Connection not made: '{wiring.name(source)}' -> "
                    f"'{wiring.name(destination)}'.  Destination is locked."
                )
            cut.append((position, driven, ends[1]))
        for position, driven, own in cut:
            # The plug that goes has no value to keep
            _unwire(scene, wiring, position, driven, keep=not own)
        scene._remove_attribute(node, attribute)
