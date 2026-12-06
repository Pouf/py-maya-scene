"""What both conversion directions share, attribute kinds, units, MEL
spellings of numbers and the `addAttr` flags of an `ATTR` chunk."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Dict, Sequence

from ..attribute_paths import leaf_name, parse_path
from ..binary import scene_chunks as sc
from ..binary.scene_chunks import Attr
from ..mel import float_literal, number_literal, quote
from ..resolvers.attribute_specs import (
    FLOAT_KINDS,
    INT_KINDS,
    NUMBER_KINDS,
    added_attribute_specs,
    attribute_specs,
)
from ..resolvers.file_attributes import type_chain

if TYPE_CHECKING:
    from ..resolvers.attribute_specs import AttributeSpec
    from ..storage.ma import AddAttr

# Attribute specs of a node by short name
Specs = Dict[str, "AttributeSpec"]

# Value tag of a numeric compound > its `setAttr -type`
TAG_TYPES = {tag: name for name, tag in sc.COMPOUND_TAGS.items()}

# Numbers `.ma` writes per statement, like Maya, who splits longer ranges
NUMBERS_PER_STATEMENT = 500

# Statements of a mesh that `.mb` stores in its `MESH` chunk
MESH_ATTRIBUTES = frozenset(("vt", "ed", "n", "fc", "cd", "cvd", "pd", "hfd"))


def node_specs(node_type: str, version: str, added: list[sc.AddedAttribute]) -> Specs:
    """Specs of a node's attributes, its added ones included, by short name.
    Read only, since a node with no added attribute gets the cached specs."""
    if not added:
        return attribute_specs(node_type, version)
    specs = dict(attribute_specs(node_type, version))
    specs.update(added_attribute_specs(added))
    return specs


def is_mesh(node_type: str) -> bool:
    """Whether `node_type` is `mesh` or derives from it."""
    return "mesh" in type_chain(node_type)


def spec_of(specs: Specs, name: str) -> AttributeSpec | None:
    return specs.get(leaf_name(name))


def element_kinds(specs: Specs, name: str) -> list[str | None]:
    """Kinds of the numbers of one element of the attribute a record names,
    empty when the schema does not know it."""
    spec = spec_of(specs, name)
    if spec is None:
        return []
    if spec.kind in NUMBER_KINDS:
        return [spec.kind]
    if spec.kind == "other" and not spec.children:
        # Generic attributes hold a double in internal units in both formats
        return ["double"]
    kinds: list[str | None] = []
    for child in spec.children:
        child_spec = specs.get(child)
        kinds.append(child_spec.kind if child_spec is not None else None)
    return kinds


def typed_kinds(specs: Specs, name: str, value_type: str) -> list[str | None]:
    """Kinds of the numbers of a numeric compound (`-type "double3"`)."""
    kinds = element_kinds(specs, name)
    if value_type[-1].isdigit():
        size, kind = int(value_type[-1]), value_type[:-1]
    else:
        # reflectanceRGB and spectrumRGB
        size, kind = 3, "float"
    if len(kinds) == size:
        return kinds
    # No schema, the numbers of an added `-dt double3` hold no unit
    plain: list[str | None] = [kind] * size
    return plain


def is_sparse(specs: Specs, name: str) -> bool:
    """Whether a record holds sparse lists, a multi child with no index
    under a multi element or range (`wl[0:13].w`)."""
    if "]." not in name or name.endswith("]"):
        return False
    path = parse_path(name)
    if len(path) < 2 or path[-1][1] is not None or path[-2][1] is None:
        return False
    spec = specs.get(path[-1][0])
    return spec is not None and spec.multi


def literal(value: float, kind: str | None) -> str:
    """`value`, in the scene's units, as `.ma` writes a number of `kind`."""
    if kind == "bool":
        return number_literal(value, boolean=True)
    if kind in INT_KINDS:
        if not math.isfinite(value):
            raise ValueError(f"{value} for a whole number")
        return str(int(round(value)))
    if kind in FLOAT_KINDS:
        return float_literal(value)
    return number_literal(value)


# `ATTR` type code > `addAttr -at` name, and the reverse
AT_NAMES = {code: types[0] for code, types in sc.ADDED_TYPES.items()}
AT_CODES = {name: code for code, name in AT_NAMES.items()}
# Value tag > `addAttr -dt` and `setAttr -type` name, and the reverse
DT_NAMES = sc.DATA_TYPES
DT_TAGS = {name: tag for tag, name in DT_NAMES.items()}
# Codes with a default value, and the type blocks of every code, as Maya writes them
_NUMBER_CODES = frozenset(
    (b"aBOL", b"aBYT", b"aCHR", b"aSI1", b"aLI1", b"aFLT", b"aDBL", b"aAGL")
    + (b"aLNR", b"aAGF", b"aLNF", b"aTIM", b"aENM")
)
_COMPATIBLE = {
    b"aDB2": b"DBL2FLT2LNG2SRT2",
    b"aFL2": b"FLT2DBL2LNG2SRT2",
    b"aLI2": b"LNG2FLT2DBL2SRT2",
    b"aSI2": b"SRT2FLT2DBL2LNG2",
    b"aDB3": b"DBL3FLT3SRT3LNG3",
    b"aFL3": b"FLT3DBL3SRT3LNG3",
    b"aSI3": b"SRT3FLT3DBL3LNG3",
    b"aLI3": b"LNG3SRT3FLT3DBL3",
    b"aRTC": b"RRGBFLT3DBL3SRT3LNG3",
    b"aSPM": b"SRGBFLT3DBL3SRT3LNG3",
    b"aDB4": b"DBL4",
    b"aCPD": b"CMPD",
}
_ONE_BLOCK = {
    b"aMSG": b"aMSG",
    b"aMTX": b"MATR",
    b"aFMX": b"MATR",
    b"aTIM": b"aTIM\0\0\0\0",
}


def _blocks(code: bytes) -> bytes:
    if code in _COMPATIBLE:
        tags = _COMPATIBLE[code]
        return sc.encode_u32(len(tags) // 4) + tags
    return _ONE_BLOCK.get(code, b"\0\0\0\0")


def addattr_words(attr: Attr) -> list[str]:
    """The `addAttr` arguments of an `ATTR`, in Maya's order."""
    words = []
    if attr.has(sc.USED_AS_PROXY):
        words.append("-uap")
    if attr.disconnect_behaviour != 2:
        words.append(f"-dcb {attr.disconnect_behaviour}")
    for flag, text in (
        (sc.STORABLE, "-s false"),
        (sc.READABLE, "-r false"),
        (sc.WRITABLE, "-w false"),
    ):
        if not attr.has(flag):
            words.append(text)
    for flag, text in (
        (sc.INTERNAL_SET, "-is true"),
        (sc.CACHED_INTERNALLY, "-ci true"),
        (sc.HIDDEN, "-h true"),
        (sc.KEYABLE, "-k true"),
        (sc.USED_AS_FILENAME, "-uaf"),
        (sc.USED_AS_COLOR, "-uac"),
        (sc.MULTI, "-m"),
        (sc.INDEX_MATTERS_OFF, "-im false"),
    ):
        if attr.has(flag):
            words.append(text)
    words += [f"-sn {quote(attr.short_name)}", f"-ln {quote(attr.long_name)}"]
    if attr.nice_name is not None:
        words.append(f"-nn {quote(attr.nice_name)}")
    words += [f"-ct {quote(c)}" for c in attr.categories]
    if attr.default and attr.code != b"aTIM":
        words.append(f"-dv {number_literal(attr.default)}")
    for value, limit in (
        (attr.minimum, "-min"),
        (attr.maximum, "-max"),
        (attr.soft_minimum, "-smn"),
        (attr.soft_maximum, "-smx"),
    ):
        if value is not None:
            words.append(f"{limit} {number_literal(value)}")
    if attr.enum_names is not None:
        words.append(f"-en {quote(attr.enum_names)}")
    if attr.code == b"aTYP":
        if attr.blocks not in DT_NAMES:
            raise ValueError(f"unknown added data type {attr.blocks!r}")
        words.append(f"-dt {quote(DT_NAMES[attr.blocks])}")
    else:
        if attr.code not in AT_NAMES:
            raise ValueError(f"unknown added attribute type {attr.code!r}")
        words.append(f"-at {quote(AT_NAMES[attr.code])}")
        if attr.code in _COMPATIBLE:
            words.append(f"-nc {attr.children}")
    if attr.parent is not None:
        words.append(f"-p {quote(attr.parent)}")
    return words


def attr_from_addattr(arguments: AddAttr) -> Attr:
    """The `ATTR` Maya stores for an `addAttr` statement."""
    if arguments.unknown:
        raise NotImplementedError(f"addAttr {arguments.unknown[0]}")
    data_type = arguments.text("-dt")
    attribute_type = arguments.text("-at")
    if data_type is not None:
        code = b"aTYP"
        if data_type not in DT_TAGS:
            raise ValueError(f"unknown added data type {data_type!r}")
        blocks = DT_TAGS[data_type]
        children = 1
    else:
        attribute_type = attribute_type or "double"
        if attribute_type not in AT_CODES:
            raise ValueError(f"unknown added attribute type {attribute_type!r}")
        code = AT_CODES[attribute_type]
        blocks = _blocks(code)
        if code == b"aCPD":
            children = int(arguments.text("-nc") or 0)
        elif code in (b"aRTC", b"aSPM"):
            children = 3
        elif code in _COMPATIBLE:
            children = int(attribute_type[-1])
        else:
            children = 2 if code == b"aTIM" else 1
    flags = bytearray(4)

    def put(flag: tuple[int, int], state: bool) -> None:
        if state:
            flags[flag[0]] |= flag[1]

    dcb = int(arguments.text("-dcb") or 2)
    if dcb not in sc.DISCONNECT_BITS:
        raise ValueError(f"unknown addAttr disconnect behaviour {dcb}")
    flags[1] |= sc.DISCONNECT_BITS[dcb]
    put(sc.USED_AS_PROXY, arguments.state("-uap", False))
    put(sc.USED_AS_FILENAME, arguments.state("-uaf", False))
    put(sc.CATEGORIES, "-ct" in arguments.values)
    put(sc.READABLE, arguments.state("-r", True))
    put(sc.WRITABLE, arguments.state("-w", True))
    put(sc.STORABLE, arguments.state("-s", True))
    put(sc.INDEX_MATTERS_OFF, not arguments.state("-im", True))
    put(sc.ENUM_NAMES, arguments.text("-en") is not None)
    put(sc.USED_AS_COLOR, arguments.state("-uac", False))
    put(sc.SOFT_MINIMUM, arguments.text("-smn") is not None)
    put(sc.SOFT_MAXIMUM, arguments.text("-smx") is not None)
    put(sc.HIDDEN, arguments.state("-h", False))
    put(sc.KEYABLE, arguments.state("-k", False))
    put(sc.NICE_NAME, arguments.text("-nn") is not None)
    put(sc.MULTI, arguments.state("-m", False))
    put(sc.MINIMUM, arguments.text("-min") is not None)
    put(sc.MAXIMUM, arguments.text("-max") is not None)
    put(sc.DEFAULT, code in _NUMBER_CODES)
    put(sc.COMPOUND, code in _COMPATIBLE)
    put(sc.PARENT, arguments.text("-p") is not None)
    put(sc.CACHED_INTERNALLY, arguments.state("-ci", False))
    put(sc.INTERNAL_SET, arguments.state("-is", False))
    long_name = arguments.text("-ln") or arguments.text("-sn")
    short_name = arguments.text("-sn") or long_name
    if long_name is None or short_name is None:
        raise ValueError("addAttr with no attribute name")
    default = None
    if code in _NUMBER_CODES:
        # Maya drops the default of a time attribute
        default = 0.0 if code == b"aTIM" else (arguments.number("-dv") or 0.0)
    return Attr(
        code,
        bytes(flags),
        children,
        blocks,
        long_name,
        short_name,
        arguments.text("-nn"),
        arguments.text("-en") if code == b"aENM" else None,
        arguments.text("-p"),
        0,
        arguments.number("-min"),
        arguments.number("-max"),
        arguments.number("-smn"),
        arguments.number("-smx"),
        tuple(arguments.values.get("-ct", ())),
        default,
    )


def check_count(count: int, name: str, value_type: str, size: int, where: str) -> None:
    """Refuse a numeric compound value with other than `size` numbers per
    element of `name`."""
    elements = 1
    for _, index in parse_path(name):
        if index is not None:
            elements *= index[1] - index[0] + 1
    if count != elements * size:
        raise ValueError(f"{count} numbers for {elements} {value_type} in {where}")


def check_numbers(
    numbers: Sequence[float], kinds: Sequence[str | None], where: str
) -> None:
    """Refuse numbers whose kind is unknown, the unit to convert them with
    unknown too, unless they are 0."""
    if kinds:
        return
    for value in numbers:
        if value != 0:
            raise ValueError(f"no schema gives the kind of the numbers of {where}")
