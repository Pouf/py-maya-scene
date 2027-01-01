"""Payload layouts of the `.mb` chunks that describe a scene.

Decoders return the fields py_maya_scene uses; encoders rebuild the payload from
them, byte for byte. Text is decoded as UTF-8 with `surrogateescape`, so any
byte sequence survives a decode/encode cycle. Layouts are documented in
`docs/file_format.md`.
"""

from __future__ import annotations

import math
import struct
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Iterator,
    List,
    NamedTuple,
    Sequence,
    Tuple,
    Union,
)

from .iff import extent

if TYPE_CHECKING:
    from .iff import AnyChunk

UUID_SIZE = 16
_U32 = struct.Struct(">I")
_DOUBLE = struct.Struct(">d")
_FLOAT = struct.Struct(">f")
_U64 = struct.Struct(">Q")
_I64 = struct.Struct(">q")
_UUID_WORDS = struct.Struct("<4I")
# An xform matrix holds scale, rotate, rotate order and 4 unknown bytes,
# translate, shear, negated scale pivot, scale pivot translate, negated rotate
# pivot, rotate pivot translate, rotate axis and joint orient quaternions,
# inverse scale, a quaternion with no `.ma` counterpart, then 8 bytes whose
# second byte holds segment scale compensate in bit 0
_XFORM = struct.Struct(">3d3dI4x3d3d3d3d3d3d4d4d3d4dBB6x")
XFORM_SIZE = _XFORM.size
# Bits of an attribute chunk's flag byte, measured against `setAttr -l`, `-av`,
# `-k` and `-cb`. A u32 count comes before a value with SIZE_FLAG. Maya sets
# FLAG_BYTE on nearly every chunk, its meaning unknown
LOCKED_BIT = 0x01
ALTERED_BIT = 0x02
KEYABLE_BIT = 0x04
SIZE_FLAG = 0x08
CHANNEL_BOX_BIT = 0x10
FLAG_BYTE = 0x20
# `CREA` flag bits. DAG and transform checked on 48k nodes against the type
# hierarchy, fixtures and production files
CREA_SHARED = 0x01
CREA_DAG = 0x04
CREA_TRANSFORM = 0x08
CREA_LOCKED = 0x10
CREA_LOCKED_UNPUBLISHED = 0x40
CREA_NO_PARENT = 0x80


def decode_text(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


def encode_text(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


class Crea(NamedTuple):
    """`CREA`: the node a group creates."""

    flags: int
    name: str
    parent: str | None
    uuid: bytes


def decode_crea(data: bytes) -> Crea:
    strings = data[1:-UUID_SIZE].split(b"\x00")
    if len(strings) not in (2, 3) or strings[-1]:
        raise ValueError(f"unexpected CREA layout: {data!r}")
    parent = decode_text(strings[1]) if len(strings) == 3 else None
    return Crea(data[0], decode_text(strings[0]), parent, data[-UUID_SIZE:])


def encode_crea(crea: Crea) -> bytes:
    parent = b"" if crea.parent is None else encode_string(crea.parent)
    return bytes((crea.flags,)) + encode_string(crea.name) + parent + crea.uuid


def format_uuid(raw: bytes) -> str:
    """Maya's text form of a node UUID: four little-endian u32 words."""
    a, b, c, d = _UUID_WORDS.unpack(raw)
    return (
        f"{a:08X}-{b >> 16:04X}-{b & 0xFFFF:04X}-{c >> 16:04X}-{c & 0xFFFF:04X}{d:08X}"
    )


def parse_uuid(text: str) -> bytes:
    """The 16 bytes of a UUID in Maya's text form, the inverse of `format_uuid`."""
    digits = text.replace("-", "")
    if len(digits) != 32:
        raise ValueError(f"not a node UUID {text!r}")
    words = [int(digits[i : i + 8], 16) for i in range(0, 32, 8)]
    return _UUID_WORDS.pack(*words)


def split_attribute(data: bytes) -> tuple[str, int, bytes]:
    """Split an attribute chunk into its name, flag byte and value bytes."""
    nul = data.index(b"\x00")
    if nul + 1 == len(data):
        raise ValueError(f"attribute with no flag byte {data!r}")
    return decode_text(data[:nul]), data[nul + 1], data[nul + 2 :]


def join_attribute(name: str, flags: int, value: bytes) -> bytes:
    return encode_string(name) + bytes((flags,)) + value


def decode_double(value: bytes) -> float:
    """`DBLE` value holding one double (also booleans, integers and enums;
    times are integer ticks under the same tag)."""
    if len(value) != 8:
        raise ValueError(f"not a single double: {value!r}")
    return float(_DOUBLE.unpack(value)[0])


# Tags of number values > struct code of one number
NUMBER_CODES = {
    b"DBLE": "d",
    b"CMPD": "d",
    b"DBL2": "d",
    b"DBL3": "d",
    b"DBL4": "d",
    b"FLT2": "f",
    b"FLT3": "f",
    b"LNG2": "i",
    b"LNG3": "i",
    b"SRT2": "h",
    b"SRT3": "h",
    b"RRGB": "f",
    b"SRGB": "f",
}
# Numeric compounds, as specs and `setAttr -type` name them > value tag
COMPOUND_TAGS = {
    "double2": b"DBL2",
    "double3": b"DBL3",
    "double4": b"DBL4",
    "float2": b"FLT2",
    "float3": b"FLT3",
    "long2": b"LNG2",
    "long3": b"LNG3",
    "short2": b"SRT2",
    "short3": b"SRT3",
    "reflectanceRGB": b"RRGB",
    "spectrumRGB": b"SRGB",
}


def is_data_tag(tag: bytes) -> bool:
    """Whether an attribute chunk of `tag` holds a data value (string,
    matrix, array...), not numbers or flags only."""
    return tag != b"FLGS" and tag not in NUMBER_CODES


def is_size_record(tag: bytes, flags: int, value: bytes) -> bool:
    """Whether an attribute chunk only gives the size of a multi, a u32."""
    return bool(flags & SIZE_FLAG) and tag in (b"FLGS", b"CMPD") and len(value) == 4


def flag_byte(
    locked: bool | None, keyable: bool | None, channel_box: bool | None
) -> int:
    """The flag byte of a new attribute chunk with these states set."""
    byte = FLAG_BYTE
    for bit, state in (
        (LOCKED_BIT, locked),
        (KEYABLE_BIT, keyable),
        (CHANNEL_BOX_BIT, channel_box),
    ):
        if state:
            byte |= bit
    return byte


def is_ticks(bits: int) -> bool:
    """Whether 8 bytes that read as a double hold int64 ticks. A positive
    tick count reads as a subnormal double and a negative one as a NaN."""
    return (bits >> 52 == 0 and bits != 0) or bits >> 52 == 0xFFF


def decode_numbers(
    tag: bytes, flags: int, value: bytes, kinds: Sequence[str | None]
) -> tuple[list[float], list[str | None]] | None:
    """The numbers of a number value and the kind of each, None for other tags.

    `kinds` gives the kind of each number of an element, in turn. Times are
    int64 ticks, and a number of unknown kind whose bits read as ticks is a
    time.
    """
    code = NUMBER_CODES.get(tag)
    if code is None:
        return None
    start = 4 if flags & SIZE_FLAG else 0
    width = struct.calcsize(code)
    count = (len(value) - start) // width
    kinds = kinds or (None,)
    found = [kinds[position % len(kinds)] for position in range(count)]
    if code != "d" or ("time" not in kinds and None not in kinds):
        # Only doubles can hold times, and no kind here is one or unknown
        unpacked = struct.unpack_from(f">{count}{code}", value, start)
        return [float(v) for v in unpacked], found
    numbers: list[float] = []
    for position, kind in enumerate(found):
        at = start + position * width
        (bits,) = _U64.unpack_from(value, at)
        if kind == "time" or (kind is None and is_ticks(bits)):
            numbers.append(float(_I64.unpack_from(value, at)[0]))
            found[position] = "time"
        else:
            numbers.append(float(_DOUBLE.unpack_from(value, at)[0]))
    return numbers, found


def number_offset(tag: bytes, flags: int, position: int) -> int:
    """Byte offset of number `position` in a number value."""
    start = 4 if flags & SIZE_FLAG else 0
    return start + position * struct.calcsize(NUMBER_CODES[tag])


def encode_number(tag: bytes, kind: str | None, number: float) -> bytes:
    """One number of a number value, a time as int64 ticks. `ValueError` for
    a number the value cannot hold."""
    code = NUMBER_CODES[tag]
    try:
        if code == "d" and kind == "time":
            return _I64.pack(round(number))
        if code in ("i", "h"):
            return struct.pack(">" + code, round(number))
        return struct.pack(">" + code, number)
    except (struct.error, OverflowError) as error:
        raise ValueError(f"{number} out of range for {tag.decode()}") from error


def pack_numbers(code: str, numbers: Sequence[float]) -> bytes:
    """`numbers` packed big-endian with the struct `code`. `ValueError` for a
    number the code cannot hold."""
    try:
        return struct.pack(f">{len(numbers)}{code}", *numbers)
    except (struct.error, OverflowError) as error:
        raise ValueError(f"number out of range for struct code {code}") from error


def encode_numbers(
    tag: bytes, numbers: Sequence[float], kinds: Sequence[str | None]
) -> bytes:
    """A number value, `kinds` giving the kind of each number of an element in turn."""
    code = NUMBER_CODES[tag]
    if code == "d" and "time" in kinds:
        parts = []
        for position, number in enumerate(numbers):
            kind = kinds[position % len(kinds)]
            parts.append(encode_number(tag, kind, number))
        return b"".join(parts)
    if code in ("i", "h"):
        try:
            numbers = [round(n) for n in numbers]
        except OverflowError as error:
            raise ValueError(f"infinite number in a {tag.decode()} value") from error
    return pack_numbers(code, numbers)


def float32(number: float) -> float:
    """`number` rounded to the nearest 32-bit float."""
    return float(_FLOAT.unpack(_FLOAT.pack(number))[0])


def float32_or_infinity(number: float) -> float:
    """`number` rounded to a 32-bit float, infinite beyond its range as Maya stores it."""
    try:
        return float32(number)
    except OverflowError:
        return math.copysign(math.inf, number)


class Xform(NamedTuple):
    """An `xform` matrix, as on `dagPose.xm`. The parts of a transform, in
    centimetres and radians, quaternions as x y z w."""

    scale: tuple[float, ...]
    rotate: tuple[float, ...]
    rotate_order: int
    translate: tuple[float, ...]
    shear: tuple[float, ...]
    scale_pivot: tuple[float, ...]
    scale_pivot_translate: tuple[float, ...]
    rotate_pivot: tuple[float, ...]
    rotate_pivot_translate: tuple[float, ...]
    rotate_axis: tuple[float, ...]
    joint_orient: tuple[float, ...]
    inverse_scale: tuple[float, ...]
    segment_scale_compensate: bool


def xform_numbers(xform: Xform) -> list[float]:
    """The numbers `.ma` writes after `"xform"`, segment scale compensate
    aside, the inverse of `xform_from_numbers`."""
    x = xform
    numbers: list[float] = [*x.scale, *x.rotate, x.rotate_order, *x.translate]
    numbers += [*x.shear, *x.scale_pivot, *x.scale_pivot_translate]
    numbers += [*x.rotate_pivot, *x.rotate_pivot_translate]
    numbers += [*x.rotate_axis, *x.joint_orient, *x.inverse_scale]
    return numbers


def xform_from_numbers(numbers: Sequence[float]) -> Xform:
    """An `xform` from the 37 numbers `.ma` writes after `"xform"`."""
    n = [float(v) for v in numbers]
    if n[6] not in range(len(ROTATE_ORDERS)):
        raise ValueError(f"xform rotate order {n[6]}")
    return Xform(
        tuple(n[0:3]),
        tuple(n[3:6]),
        int(n[6]),
        tuple(n[7:10]),
        tuple(n[10:13]),
        tuple(n[13:16]),
        tuple(n[16:19]),
        tuple(n[19:22]),
        tuple(n[22:25]),
        tuple(n[25:29]),
        tuple(n[29:33]),
        tuple(n[33:36]),
        bool(n[36]),
    )


DataValue = Union[List[float], List[Tuple[float, ...]], Xform]
# Axes of each rotate order, the first one applied first
ROTATE_ORDERS = ("xyz", "yzx", "zxy", "xzy", "yxz", "zyx")


def rotation_quaternion(xform: Xform) -> tuple[float, float, float, float]:
    """The rotation of an `xform` as a quaternion (x, y, z, w), which `.mb`
    stores after the inverse scale and `.ma` leaves out."""
    return angles_quaternion(xform.rotate, xform.rotate_order)


def angles_quaternion(
    angles: Sequence[float], order: int
) -> tuple[float, float, float, float]:
    """The quaternion (x, y, z, w) of angles in a rotate order, as Maya
    makes it, a quaternion per axis in turn. Its sign follows the angles, a
    whole turn more on one axis gives the opposite quaternion."""
    x, y, z, w = 0.0, 0.0, 0.0, 1.0
    for axis in ROTATE_ORDERS[order]:
        angle = angles["xyz".index(axis)] / 2
        s, c = math.sin(angle), math.cos(angle)
        a = (
            s if axis == "x" else 0.0,
            s if axis == "y" else 0.0,
            s if axis == "z" else 0.0,
        )
        # This axis's rotation applied after the ones so far
        x, y, z, w = (
            c * x + a[0] * w + a[1] * z - a[2] * y,
            c * y + a[1] * w + a[2] * x - a[0] * z,
            c * z + a[2] * w + a[0] * y - a[1] * x,
            c * w - a[0] * x - a[1] * y - a[2] * z,
        )
    return x, y, z, w


def group_numbers(numbers: Sequence[float], size: int) -> list[tuple[float, ...]]:
    """`numbers` cut into tuples of `size`."""
    groups = []
    for start in range(0, len(numbers) - size + 1, size):
        groups.append(tuple(numbers[start : start + size]))
    return groups


def decode_data(tag: bytes, value: bytes) -> DataValue | None:
    """Array and matrix values of `I32#`, `FLT#`, `DBL#`, `PNT#` with 4
    doubles per point, `VEC#` with 3 per vector, `MAT#` with 16 per matrix
    and `MATR` with 16 doubles or an `xform`. None for other tags. Arrays
    have no count, the value size gives it."""
    if tag == b"I32#":
        if len(value) % 4:
            raise ValueError(f"unexpected I32# size {len(value)}")
        return [float(v) for v in struct.unpack(f">{len(value) // 4}i", value)]
    if tag == b"FLT#":
        return decode_floats(value)
    if tag not in (b"DBL#", b"PNT#", b"VEC#", b"MAT#", b"MATR"):
        return None
    if tag == b"MATR" and len(value) == XFORM_SIZE:
        fields = _XFORM.unpack(value)
        xform = xform_from_numbers(list(fields[:36]) + [fields[-1] & 1])
        return xform._replace(
            scale_pivot=tuple(-v for v in xform.scale_pivot),
            rotate_pivot=tuple(-v for v in xform.rotate_pivot),
        )
    if len(value) % 8:
        raise ValueError(f"unexpected {tag.decode()} size {len(value)}")
    doubles = [float(v) for v in struct.unpack(f">{len(value) // 8}d", value)]
    if tag == b"PNT#":
        return group_numbers(doubles, 4)
    if tag == b"VEC#":
        return group_numbers(doubles, 3)
    if tag == b"MAT#":
        if len(doubles) % 16:
            raise ValueError(f"unexpected MAT# size {len(value)}")
        return group_numbers(doubles, 16)
    return doubles


def decode_int64s(value: bytes) -> list[int]:
    """`I64#` value, 64-bit numbers with no count."""
    if len(value) % 8:
        raise ValueError(f"unexpected I64# size {len(value)}")
    return list(struct.unpack(f">{len(value) // 8}q", value))


def encode_data(tag: bytes, value: DataValue) -> bytes:
    """The inverse of `decode_data`, `FLT#` included."""
    if isinstance(value, Xform):
        x = value
        words: list[float] = [*x.scale, *x.rotate, x.rotate_order, *x.translate]
        words += list(x.shear) + [-v for v in x.scale_pivot]
        words += list(x.scale_pivot_translate) + [-v for v in x.rotate_pivot]
        words += [*x.rotate_pivot_translate, *x.rotate_axis, *x.joint_orient]
        words += list(x.inverse_scale) + list(rotation_quaternion(x))
        # A byte whose meaning is not known, 1 in nearly every file, then
        # segment scale compensate
        words += [1, int(x.segment_scale_compensate)]
        return _XFORM.pack(*words)
    numbers: list[float] = []
    for item in value:
        if isinstance(item, tuple):
            numbers.extend(item)
        else:
            numbers.append(item)
    code = {b"I32#": "i", b"FLT#": "f"}.get(tag, "d")
    if code == "i":
        try:
            numbers = [round(n) for n in numbers]
        except OverflowError as error:
            raise ValueError("infinite number in an Int32Array") from error
    return pack_numbers(code, numbers)


def decode_floats(value: bytes) -> list[float]:
    """`FLT#` value, 32-bit floats with no count."""
    if len(value) % 4:
        raise ValueError(f"unexpected FLT# size {len(value)}")
    return [float(v) for v in struct.unpack(f">{len(value) // 4}f", value)]


# Component list tags > component name and its number of indices
COMPONENT_TAGS = {
    b"CMDV": ("vtx", 1),
    b"CMDE": ("e", 1),
    b"CMDF": ("f", 1),
    b"CMDM": ("map", 1),
    b"MVFC": ("vtxFace", 2),
    b"CCCV": ("cv", 1),
    b"CCEP": ("ep", 1),
    b"CSCV": ("cv", 2),
    b"CSFC": ("sf", 2),
    b"CLAT": ("pt", 3),
}
_COMPONENT_NAMES = {names: tag for tag, names in COMPONENT_TAGS.items()}
# An index range start that stands for every index (`*`)
_ALL = 0xFFFFFFFF


def read_components(cursor: Cursor) -> list[tuple[bytes, list[int]]]:
    """A component list, per entry its tag and the start and end index of
    each dimension of each range. A u32 entry count, per entry a component
    tag, a u32 range count, then the indices."""
    entries = []
    for _ in range(cursor.u32()):
        tag = cursor.take(4)
        if tag not in COMPONENT_TAGS:
            raise ValueError(f"unknown component tag {tag!r}")
        count = 2 * COMPONENT_TAGS[tag][1] * cursor.u32()
        entries.append((tag, cursor.array("I", count)))
    return entries


def decode_components(value: bytes) -> list[str]:
    """`CMP#` value as `.ma` writes it, one string per range (`vtx[0:3]`)."""
    cursor = Cursor(value)
    texts = []
    for tag, indices in read_components(cursor):
        name, dimensions = COMPONENT_TAGS[tag]
        for first in range(0, len(indices), 2 * dimensions):
            text = name
            for position in range(first, first + 2 * dimensions, 2):
                start, end = indices[position], indices[position + 1]
                if start == _ALL:
                    text += "[*]"
                elif start == end:
                    text += f"[{start}]"
                else:
                    text += f"[{start}:{end}]"
            texts.append(text)
    if cursor.pos != len(value):
        raise ValueError(f"unexpected bytes after a component list {value!r}")
    return texts


def encode_components(texts: list[str], grouped: bool = False) -> bytes:
    """A `CMP#` value from `.ma` strings, one entry per string as Maya stores
    a list it reads from `.ma`. With `grouped`, ranges of one component in a
    row share an entry, as in `MESH` tags. A `*` keeps an end index of 0,
    which Maya ignores."""
    entries: list[tuple[bytes, list[bytes]]] = []
    for text in texts:
        name, bracket, rest = text.partition("[")
        indices = rest[:-1].split("][") if bracket else []
        tag = _COMPONENT_NAMES.get((name, len(indices)))
        if tag is None or not rest.endswith("]"):
            raise ValueError(f"unknown component {text!r}")
        words = []
        for index in indices:
            if index == "*":
                words += [_ALL, 0]
            else:
                start, _, end = index.partition(":")
                words += [int(start), int(end or start)]
        if not grouped or not entries or entries[-1][0] != tag:
            entries.append((tag, []))
        entries[-1][1].append(pack_numbers("I", words))
    parts = [_U32.pack(len(entries))]
    for tag, ranges in entries:
        parts += [tag, _U32.pack(len(ranges))] + ranges
    return b"".join(parts)


def decode_sparse(value: bytes) -> list[list[tuple[int, float]]]:
    """A `DBLE` value over a range of elements whose child multi is sparse
    (`wl[0:13].w`). Per element a u32 count, then that many u32 index and
    double pairs."""
    cursor = Cursor(value)
    elements = []
    while cursor.pos < len(value):
        pairs = []
        for _ in range(cursor.u32()):
            index = cursor.u32()
            pairs.append((index, cursor.double()))
        elements.append(pairs)
    return elements


def encode_sparse(elements: list[list[tuple[int, float]]]) -> bytes:
    parts = []
    for pairs in elements:
        parts.append(_U32.pack(len(pairs)))
        for index, number in pairs:
            parts += [encode_u32(index), _DOUBLE.pack(number)]
    return b"".join(parts)


def decode_string(value: bytes) -> str:
    """`STR ` value: NUL-terminated text."""
    if not value.endswith(b"\x00"):
        raise ValueError(f"unterminated string value: {value!r}")
    return decode_text(value[:-1])


def encode_string(text: str) -> bytes:
    if "\x00" in text:
        raise ValueError(f"{text!r} holds a NUL character")
    return encode_text(text) + b"\x00"


def decode_string_array(value: bytes) -> list[str]:
    """`STR#` value: a u32 count, then that many NUL-terminated strings."""
    if len(value) < 4:
        raise ValueError(f"unexpected string array layout: {value!r}")
    (count,) = _U32.unpack_from(value)
    strings = value[4:].split(b"\x00")
    if len(strings) != count + 1 or strings[-1]:
        raise ValueError(f"unexpected string array layout: {value!r}")
    return [decode_text(s) for s in strings[:-1]]


def encode_string_array(texts: list[str]) -> bytes:
    return _U32.pack(len(texts)) + b"".join(encode_string(t) for t in texts)


class AddedAttribute(NamedTuple):
    """`ATTR`: an attribute the file adds to its node with `addAttr`.

    `kind` names the value kind as attribute specs do (`double`, `linear`,
    `double3`, `string`...), `parent` is the parent's long name, `default`
    and the limits are in internal units, None when the file stores none.
    `data_type` is the `-dt` name of an attribute holding data, None for
    the others. `disconnect_behaviour` is what a plug does once disconnected,
    0 for an element that goes, 1 back to the default, 2 nothing.
    """

    long_name: str
    short_name: str
    used_as_filename: bool
    kind: str = "double"
    parent: str | None = None
    multi: bool = False
    keyable: bool = False
    storable: bool = True
    default: float | None = None
    hidden: bool = False
    readable: bool = True
    writable: bool = True
    used_as_color: bool = False
    enum_names: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    soft_minimum: float | None = None
    soft_maximum: float | None = None
    data_type: str | None = None
    index_matters: bool = True
    disconnect_behaviour: int = 2
    nice_name: str | None = None
    categories: tuple[str, ...] = ()
    used_as_proxy: bool = False


# `ATTR` type code > `addAttr -at` name and the value kind specs give it
ADDED_TYPES = {
    b"aBOL": ("bool", "bool"),
    b"aBYT": ("byte", "byte"),
    b"aCHR": ("char", "char"),
    b"aSI1": ("short", "short"),
    b"aLI1": ("long", "long"),
    b"aFLT": ("float", "float"),
    b"aDBL": ("double", "double"),
    b"aAGL": ("doubleAngle", "angle"),
    b"aLNR": ("doubleLinear", "linear"),
    b"aAGF": ("floatAngle", "fangle"),
    b"aLNF": ("floatLinear", "flinear"),
    b"aTIM": ("time", "time"),
    b"aENM": ("enum", "enum"),
    b"aMSG": ("message", "message"),
    b"aMTX": ("matrix", "matrix"),
    b"aFMX": ("fltMatrix", "fltMatrix"),
    b"aFL2": ("float2", "float2"),
    b"aDB2": ("double2", "double2"),
    b"aLI2": ("long2", "long2"),
    b"aSI2": ("short2", "short2"),
    b"aFL3": ("float3", "float3"),
    b"aDB3": ("double3", "double3"),
    b"aLI3": ("long3", "long3"),
    b"aSI3": ("short3", "short3"),
    b"aDB4": ("double4", "double4"),
    b"aRTC": ("reflectance", "float3"),
    b"aSPM": ("spectrum", "float3"),
    b"aCPD": ("compound", "compound"),
}
# Value tag > `addAttr -dt` and `setAttr -type` name
DATA_TYPES = {
    b"STR ": "string",
    b"STR#": "stringArray",
    b"MATR": "matrix",
    b"DBL#": "doubleArray",
    b"I32#": "Int32Array",
    b"PNT#": "pointArray",
    b"VEC#": "vectorArray",
    b"MESH": "mesh",
    b"NRBC": "nurbsCurve",
    b"NRBS": "nurbsSurface",
    b"CMP#": "componentList",
    b"ATAL": "attributeAlias",
    b"FLT#": "floatArray",
    b"LATT": "lattice",
    **{tag: name for name, tag in COMPOUND_TAGS.items()},
    b"I64#": "Int64Array",
    b"MAT#": "matrixArray",
}
DATA_TAGS = {name: tag for tag, name in DATA_TYPES.items()}
# Numbers per element of the array types
ARRAY_SIZES = {
    "doubleArray": 1,
    "floatArray": 1,
    "Int32Array": 1,
    "pointArray": 4,
    "vectorArray": 3,
    "matrixArray": 16,
}
# `-dt` names that specs use as kinds. Specs give every other typed attribute
# the kind `data`
DATA_KINDS = frozenset(
    (
        "string stringArray matrix doubleArray floatArray Int32Array pointArray "
        "vectorArray mesh nurbsCurve nurbsSurface componentList attributeAlias"
    ).split()
)

# `ATTR` flag bits, by byte. Byte 1 bits 0x40 and 0x80 hold the disconnect
# behaviour, both for 2 (the default), 0x80 alone for 0, 0x40 alone for 1
USED_AS_PROXY = (0, 0x01)
USED_AS_FILENAME = (1, 0x01)
CATEGORIES = (1, 0x02)
READABLE = (1, 0x08)
WRITABLE = (1, 0x10)
STORABLE = (1, 0x20)
INDEX_MATTERS_OFF = (2, 0x01)
ENUM_NAMES = (2, 0x02)
USED_AS_COLOR = (2, 0x04)
SOFT_MINIMUM = (2, 0x08)
SOFT_MAXIMUM = (2, 0x10)
HIDDEN = (2, 0x20)
KEYABLE = (2, 0x40)
NICE_NAME = (2, 0x80)
MULTI = (3, 0x01)
MINIMUM = (3, 0x02)
MAXIMUM = (3, 0x04)
DEFAULT = (3, 0x08)
COMPOUND = (3, 0x10)
PARENT = (3, 0x20)
CACHED_INTERNALLY = (3, 0x40)
INTERNAL_SET = (3, 0x80)
DISCONNECT_BITS = {2: 0xC0, 0: 0x80, 1: 0x40}


class Attr(NamedTuple):
    """`ATTR`, one `addAttr` with every field the chunk holds.

    `blocks` are the type blocks as stored after the child count. Numbers
    are in internal units. `extra` is a u32 after the names, 0 so far.
    """

    code: bytes
    flags: bytes
    children: int
    blocks: bytes
    long_name: str
    short_name: str
    nice_name: str | None = None
    enum_names: str | None = None
    parent: str | None = None
    extra: int = 0
    minimum: float | None = None
    maximum: float | None = None
    soft_minimum: float | None = None
    soft_maximum: float | None = None
    categories: tuple[str, ...] = ()
    default: float | None = None

    def has(self, flag: tuple[int, int]) -> bool:
        return bool(self.flags[flag[0]] & flag[1])

    @property
    def disconnect_behaviour(self) -> int:
        bits = self.flags[1] & 0xC0
        for value, expected in DISCONNECT_BITS.items():
            if bits == expected:
                return value
        raise ValueError(f"unknown disconnect behaviour bits in {self.long_name}")


def attr_blocks_size(data: bytes) -> int:
    """Bytes of the type blocks that follow the child count of an `ATTR`.
    Compounds (`aCPD`, `aDB3`, `aRTC`...), flagged as such, have a u32 count
    and that many 4-byte value tags, `aTIM` two blocks, other codes one."""
    if data[:4] == b"aTIM":
        return 8
    if data[4 + COMPOUND[0]] & COMPOUND[1]:
        return 4 + 4 * int(_U32.unpack_from(data, 12)[0])
    return 4


def decode_attr(data: bytes) -> Attr:
    """`ATTR`, a type code, 4 flag bytes, a u32 child count, type blocks,
    `long\\0short\\0`, then in turn the nice name, parent, enum names, a u32,
    minimum, maximum, soft minimum, soft maximum, categories (a u32 count and
    the names) and `DBLE` with the default, each when its flag announces it."""
    if len(data) < 16:
        raise ValueError(f"unexpected ATTR layout {data!r}")
    code, flags = data[:4], data[4:8]
    end = 12 + attr_blocks_size(data)
    cursor = Cursor(data)
    cursor.pos = end
    fields: dict[str, Any] = {
        "long_name": cursor.string(),
        "short_name": cursor.string(),
    }
    if flags[NICE_NAME[0]] & NICE_NAME[1]:
        fields["nice_name"] = cursor.string()
    if flags[PARENT[0]] & PARENT[1]:
        fields["parent"] = cursor.string()
    if code == b"aENM" and flags[ENUM_NAMES[0]] & ENUM_NAMES[1]:
        fields["enum_names"] = cursor.string()
    fields["extra"] = cursor.u32()
    for flag, field in (
        (MINIMUM, "minimum"),
        (MAXIMUM, "maximum"),
        (SOFT_MINIMUM, "soft_minimum"),
        (SOFT_MAXIMUM, "soft_maximum"),
    ):
        if flags[flag[0]] & flag[1]:
            fields[field] = cursor.double()
    if flags[CATEGORIES[0]] & CATEGORIES[1]:
        fields["categories"] = tuple(cursor.string() for _ in range(cursor.u32()))
    if flags[DEFAULT[0]] & DEFAULT[1]:
        if data[cursor.pos : cursor.pos + 4] != b"DBLE":
            raise ValueError(f"unexpected ATTR default layout {data!r}")
        cursor.pos += 4
        fields["default"] = cursor.double()
    if cursor.pos != len(data):
        raise ValueError(f"unexpected bytes after an ATTR {data!r}")
    children = _U32.unpack_from(data, 8)[0]
    return Attr(code, flags, children, data[12:end], **fields)


def encode_attr(attr: Attr) -> bytes:
    parts = [attr.code, attr.flags, encode_u32(attr.children), attr.blocks]
    parts += [encode_string(attr.long_name), encode_string(attr.short_name)]
    for text in (attr.nice_name, attr.parent, attr.enum_names):
        if text is not None:
            parts.append(encode_string(text))
    parts.append(_U32.pack(attr.extra))
    for number in (attr.minimum, attr.maximum, attr.soft_minimum, attr.soft_maximum):
        if number is not None:
            parts.append(_DOUBLE.pack(number))
    if attr.has(CATEGORIES):
        parts.append(_U32.pack(len(attr.categories)))
        parts += [encode_string(c) for c in attr.categories]
    if attr.default is not None:
        parts += [b"DBLE", _DOUBLE.pack(attr.default)]
    return b"".join(parts)


def decode_added_attribute(data: bytes) -> AddedAttribute:
    """The parts of an `ATTR` that attribute specs need."""
    return added_attribute(decode_attr(data))


def added_attribute(attr: Attr) -> AddedAttribute:
    """The parts of a decoded `ATTR` that attribute specs need."""
    name = None
    if attr.code == b"aTYP":
        name = DATA_TYPES.get(attr.blocks)
        kind = name if name in DATA_KINDS else "data"
    elif attr.code in ADDED_TYPES:
        kind = ADDED_TYPES[attr.code][1]
    else:
        kind = "other"
    return AddedAttribute(
        attr.long_name,
        attr.short_name,
        attr.has(USED_AS_FILENAME),
        kind,
        attr.parent,
        attr.has(MULTI),
        attr.has(KEYABLE),
        attr.has(STORABLE),
        attr.default if attr.has(DEFAULT) else None,
        attr.has(HIDDEN),
        attr.has(READABLE),
        attr.has(WRITABLE),
        attr.has(USED_AS_COLOR),
        attr.enum_names,
        attr.minimum,
        attr.maximum,
        attr.soft_minimum,
        attr.soft_maximum,
        name,
        not attr.has(INDEX_MATTERS_OFF),
        attr.disconnect_behaviour,
        attr.nice_name,
        attr.categories,
        attr.has(USED_AS_PROXY),
    )


# `ReferenceChunk.flag`, what the name before it is. A prefix the nodes are
# renamed with, the namespace they go in, or the prefix of those whose name
# is taken once they are loaded in the default namespace
RENAMING_PREFIX = 0
NAMESPACE = 1
DEFAULT_NAMESPACE = 2


class ReferenceChunk(NamedTuple):
    """Every field of a `FRDI` or `FREF` payload. `flag` says whether
    `namespace` is one (`-ns`) or a renaming prefix (`-rpr`, `-dns -rpr`),
    `options` is the `-op` string, `shared` the kinds of nodes it shares with
    the scene, by their place in `SHARED_NODES`."""

    depth: int
    path: str
    namespace: str
    flag: int
    deferred: bool
    node: str
    options: str
    file_type: str
    shared: tuple[int, ...] = ()
    shared_file: bool = False


# What `file -sharedNodes` names, in the order of their numbers
SHARED_NODES = (
    "displayLayers",
    "shadingNetworks",
    "renderLayersByName",
    "renderLayersById",
)
# NUL bytes after the reference node and at the end
_REFERENCE_PADDING = {True: (3, 0), False: (8, 9)}


def decode_reference_chunk(data: bytes, with_depth: bool) -> ReferenceChunk:
    """`[u32 depth] path\\0 namespace\\0 flag deferred node\\0`, NUL bytes (3 in
    `FRDI`, 8 in `FREF`), `options\\0 file type\\0`, the count of shared kinds
    then each, whether the file is shared, NUL bytes (none, 9).

    `FREF` has no depth, its references are all depth 1.
    """
    cursor = Cursor(data)
    depth = cursor.u32() if with_depth else 1
    path = cursor.string()
    namespace = cursor.string()
    flag, deferred = cursor.take(2)
    node = cursor.string()
    cursor.take(_REFERENCE_PADDING[with_depth][0])
    options = cursor.string()
    file_type = cursor.string()
    shared = tuple(cursor.take(cursor.take(1)[0]))
    shared_file = cursor.take(1) == b"\x01"
    reference = ReferenceChunk(
        depth,
        path,
        namespace,
        flag,
        deferred == 1,
        node,
        options,
        file_type,
        shared,
        shared_file,
    )
    if encode_reference_chunk(reference, with_depth) != data:
        raise ValueError(f"unexpected reference layout {data!r}")
    return reference


def encode_reference_chunk(reference: ReferenceChunk, with_depth: bool) -> bytes:
    after_node, end = _REFERENCE_PADDING[with_depth]
    shared = reference.shared
    return b"".join(
        (
            encode_u32(reference.depth) if with_depth else b"",
            encode_string(reference.path),
            encode_string(reference.namespace),
            bytes((reference.flag, reference.deferred)),
            encode_string(reference.node),
            b"\x00" * after_node,
            encode_string(reference.options),
            encode_string(reference.file_type),
            bytes((len(shared), *shared, reference.shared_file)),
            b"\x00" * end,
        )
    )


def decode_includes(data: bytes) -> list[str]:
    """`INCL`: paths, each followed by `(`."""
    return [decode_text(p) for p in data.split(b"(")[:-1]]


def encode_includes(paths: list[str]) -> bytes:
    return b"".join(encode_text(p) + b"(" for p in paths)


class Plugin(NamedTuple):
    """`PLUG`: a required plugin and the ids of the node types it provides."""

    name: str
    version: str
    requires: str
    node_types: dict[int, str]


def decode_plugin(data: bytes) -> Plugin:
    name, version, requires, rest = data.split(b"\x00", 3)
    node_types = {}
    cursor = Cursor(rest)
    while cursor.pos < len(rest):
        type_name = cursor.string()
        node_types[cursor.u32()] = type_name
    return Plugin(
        decode_text(name), decode_text(version), decode_text(requires), node_types
    )


def encode_plugin(plugin: Plugin) -> bytes:
    parts = [encode_string(plugin.name), encode_string(plugin.version)]
    parts.append(encode_string(plugin.requires))
    for type_id, name in plugin.node_types.items():
        parts += [encode_string(name), _U32.pack(type_id)]
    return b"".join(parts)


def decode_file_info(data: bytes) -> tuple[str, str]:
    """`FINF`: `key\\0value\\0`."""
    key, value, _ = data.split(b"\x00")
    return decode_text(key), decode_text(value)


def encode_file_info(key: str, value: str) -> bytes:
    return encode_string(key) + encode_string(value)


# `DATS`, a data structure's format then its description, the layout of `FINF`
decode_data_structure = decode_file_info
encode_data_structure = encode_file_info


def trailer_offset(chunks: Sequence[AnyChunk]) -> int:
    """The `BCSZ` value after `chunks` in the trailer group, the distance
    from the start of the group to the `BCSZ` chunk."""
    offset = 16 + 4
    for chunk in chunks:
        offset += extent(chunk)
    return offset


def decode_connection(data: bytes) -> tuple[int, str, str]:
    """`CWFL`: flag byte, source plug, destination plug."""
    source, destination, _ = data[1:].split(b"\x00")
    return data[0], decode_text(source), decode_text(destination)


def encode_connection(flags: int, source: str, destination: str) -> bytes:
    return bytes((flags,)) + encode_string(source) + encode_string(destination)


def decode_instance(data: bytes) -> tuple[int, str, str]:
    """`PRNT` (`parent -add`): flag byte, instanced node path, extra parent."""
    child, parent, _ = data[1:].split(b"\x00")
    return data[0], decode_text(child), decode_text(parent)


def encode_instance(flags: int, child: str, parent: str) -> bytes:
    return bytes((flags,)) + encode_string(child) + encode_string(parent)


def decode_relationship(data: bytes) -> tuple[str, str, list[str]]:
    """`RELA`: kind, node, u32 count, then that many plugs."""
    cursor = Cursor(data)
    kind, node = cursor.string(), cursor.string()
    plugs = [cursor.string() for _ in range(cursor.u32())]
    if cursor.pos != len(data):
        raise ValueError(f"unexpected bytes after the relationship plugs: {data!r}")
    return kind, node, plugs


def encode_relationship(kind: str, node: str, plugs: list[str]) -> bytes:
    return (
        encode_string(kind)
        + encode_string(node)
        + _U32.pack(len(plugs))
        + b"".join(encode_string(p) for p in plugs)
    )


def encode_u32(value: int) -> bytes:
    if not 0 <= value < 2**32:
        raise ValueError(f"{value} is not a u32")
    return _U32.pack(value)


_METADATA_HEAD = b"\x00raw\x00"


def decode_metadata(data: bytes) -> str:
    """`SMTD`: `\\0raw\\0`, metadata text in Maya's raw format (UTF-8), `\\0`."""
    if not (data.startswith(_METADATA_HEAD) and data.endswith(b"\x00")):
        raise ValueError(f"unexpected metadata layout: {data[:16]!r}")
    return decode_text(data[len(_METADATA_HEAD) : -1])


def encode_metadata(text: str) -> bytes:
    return _METADATA_HEAD + encode_string(text)


# Edit kind > what each string after it holds: a node ("n"), a plug ("p"), MEL
# values ("v"), an attribute name or flags ("-")
_EDIT_ROLES = {
    0: "nn-",  # parent: node, new parent, flags
    1: "n---",  # addAttr: node, long name, short name, arguments
    2: "n-v",  # setAttr: node, attribute, arguments
    3: "pp-",  # disconnectAttr: source, destination, flags
    4: "n--",  # deleteAttr: node, attribute, flags
    8: "n-",  # lock attribute: node, attribute
    9: "n-",  # unlock attribute: node, attribute
}
# Kind 5, connectAttr through placeholders ("h") of the reference node ("o"),
# starts with a u32 side: 3 or 4 when one end is referenced, 0 when both are.
# It ends with the plug of `-referenceDest` ("d")
_CONNECTION_EDIT = 5
_CONNECTION_ROLES, _CONNECTION_ROLES_BOTH = "ophd", "opphhd"


def edit_roles(kind: int, side: int | None) -> str:
    """What each string of an edit holds, one letter for each. `ValueError`
    for a kind not yet known."""
    if kind == _CONNECTION_EDIT:
        return _CONNECTION_ROLES_BOTH if side == 0 else _CONNECTION_ROLES
    if kind not in _EDIT_ROLES:
        raise ValueError(f"unknown reference edit kind {kind}")
    return _EDIT_ROLES[kind]


class ReferenceEdit(NamedTuple):
    """One reference edit. `side` (kind 5 only): 3 when the referenced plug is
    the source of the connection, 4 when it is the destination, 0 when both
    ends are referenced."""

    kind: int
    side: int | None
    strings: list[str]

    @property
    def plugs(self) -> list[str]:
        """The referenced ends of a connection made or broken."""
        return self._of_role("p")

    @property
    def placeholders(self) -> list[str]:
        """The placeholders a connection goes through, one for each of
        `plugs`."""
        return self._of_role("h")

    def _of_role(self, role: str) -> list[str]:
        roles = edit_roles(self.kind, self.side)
        return [text for one, text in zip(roles, self.strings) if one == role]

    def mapped(self, change: Callable[[str, str], str]) -> ReferenceEdit:
        """The edit with what `change` gives for the role and the text of each
        string."""
        roles = edit_roles(self.kind, self.side)
        strings = [change(role, text) for role, text in zip(roles, self.strings)]
        return self._replace(strings=strings)


EditGroup = Tuple[str, List[ReferenceEdit]]


class ReferenceEdits(NamedTuple):
    """`REFE` value: the owning reference node, then two sections of edits
    grouped by the reference node they apply to. The first holds the edits
    Maya has not made, the second those it made."""

    owner: str
    sections: list[list[EditGroup]]

    def all_edits(self) -> Iterator[tuple[str, ReferenceEdit]]:
        for section in self.sections:
            for node, edits in section:
                for edit in edits:
                    yield node, edit

    def groups(self) -> dict[str, list[ReferenceEdit]]:
        """The edits of both sections by the reference node they apply to."""
        groups: dict[str, list[ReferenceEdit]] = {}
        for section in self.sections:
            for node, edits in section:
                groups.setdefault(node, []).extend(edits)
        return groups

    def strings(self) -> list[str]:
        """Every string in file order, the owner then per group its node and
        edit strings."""
        strings = [self.owner]
        for section in self.sections:
            for node, edits in section:
                strings.append(node)
                for edit in edits:
                    strings.extend(edit.strings)
        return strings


class Cursor:
    """Reads a payload in turn, `ValueError` past its end."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def _check(self, size: int) -> None:
        if self.pos + size > len(self.data):
            raise ValueError("value cut short")

    def string(self) -> str:
        end = self.data.index(b"\x00", self.pos)
        text = decode_text(self.data[self.pos : end])
        self.pos = end + 1
        return text

    def take(self, size: int) -> bytes:
        self._check(size)
        raw = self.data[self.pos : self.pos + size]
        self.pos += size
        return raw

    def u32(self) -> int:
        self._check(4)
        value = int.from_bytes(self.data[self.pos : self.pos + 4], "big")
        self.pos += 4
        return value

    def double(self) -> float:
        self._check(8)
        (value,) = _DOUBLE.unpack_from(self.data, self.pos)
        self.pos += 8
        return float(value)

    def array(self, code: str, count: int) -> list[Any]:
        width = struct.calcsize(code)
        self._check(width * count)
        values = struct.unpack_from(f">{count}{code}", self.data, self.pos)
        self.pos += width * count
        return list(values)


def _decode_edit(cursor: Cursor) -> ReferenceEdit:
    kind = cursor.u32()
    side = cursor.u32() if kind == _CONNECTION_EDIT else None
    return ReferenceEdit(kind, side, [cursor.string() for _ in edit_roles(kind, side)])


def _decode_section(cursor: Cursor) -> list[EditGroup]:
    groups = []
    for _ in range(cursor.u32()):
        node = cursor.string()
        groups.append((node, [_decode_edit(cursor) for _ in range(cursor.u32())]))
    return groups


def decode_reference_edits(value: bytes) -> ReferenceEdits:
    """Decode a `REFE` value; raises `ValueError` on an edit kind not yet known."""
    cursor = Cursor(value)
    owner = cursor.string()
    sections = [_decode_section(cursor) for _ in range(2)]
    if cursor.pos != len(value):
        raise ValueError(
            f"{len(value) - cursor.pos} unexpected bytes after the edits of {owner}"
        )
    return ReferenceEdits(owner, sections)


def encode_reference_edits(edits: ReferenceEdits) -> bytes:
    parts = [encode_string(edits.owner)]
    for section in edits.sections:
        parts.append(_U32.pack(len(section)))
        for node, node_edits in section:
            parts += [encode_string(node), _U32.pack(len(node_edits))]
            for edit in node_edits:
                parts.append(encode_u32(edit.kind))
                if edit.side is not None:
                    parts.append(encode_u32(edit.side))
                parts += [encode_string(s) for s in edit.strings]
    return b"".join(parts)


def type_id_of(form_type: bytes) -> int:
    """Node type id stored as a group's form type (big-endian u32)."""
    return int.from_bytes(form_type, "big")
