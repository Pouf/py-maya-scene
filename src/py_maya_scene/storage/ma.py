"""Scene records over a Maya ASCII (`.ma`) statement list.

Only the statements py_maya_scene interprets are tokenized, lazily; edits replace
single tokens, so the rest of a statement keeps Maya's own layout.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Callable, Collection, List, Sequence, cast

from ..ascii import Document, Token
from ..ascii.values import (
    array_words,
    curve_words,
    edits_words,
    lattice_words,
    matrix_words,
    mesh_statements,
    poly_faces_words,
    read_array,
    read_component_data,
    read_curve,
    read_edits,
    read_lattice,
    read_matrix,
    read_poly_faces,
    read_sparse,
    read_strings,
    read_surface,
    sparse_words,
    strings_words,
    surface_words,
)
from ..attribute_paths import (
    check_path,
    index_text,
    renamed_path,
    root_name,
    split_range,
)
from ..binary import geometry as geo
from ..binary import scene_chunks as sc
from ..binary.scene_chunks import (
    ADDED_TYPES,
    COMPOUND_TAGS,
    DATA_KINDS,
    DEFAULT_NAMESPACE,
    NAMESPACE,
    RENAMING_PREFIX,
    SHARED_NODES,
    AddedAttribute,
    Attr,
    DataValue,
    ReferenceChunk,
    ReferenceEdits,
    float32_or_infinity,
    group_numbers,
)
from ..data.node_types import DEFAULT_NODES, PARENT_TYPES
from ..mel import (
    bare_word,
    float_literal,
    number,
    number_literal,
    quote,
    raw_literal,
)
from ..resolvers.file_attributes import type_chain
from ..resolvers.schema import TYPE_IDS
from ..units import Units, short_unit_name
from .base import (
    AttributeRecord,
    AttributeValue,
    ConnectionRecord,
    Geometry,
    InstanceRecord,
    NodeRecord,
    Numbers,
    Plugin,
    RecordFlags,
    ReferenceRecord,
    RelationshipRecord,
    Replacer,
    SceneStorage,
    file_type_for,
    merged_requires,
    remove_items,
)

# Statements that belong to the node created or selected just before them
_NODE_STATEMENTS = ("setAttr", "addAttr", "rename", "lockNode")
_VALUE_TYPES = {"string": "STR", "stringArray": "STR#", "dataReferenceEdits": "REFE"}
# `setAttr -type` of values made of numbers alone, None for no type
_NUMBER_TYPES = (None, *COMPOUND_TAGS)


# Long spellings of the flags read here, for the commands that read them,
# `setAttr` and `addAttr` aside. Maya writes short flags, but scripts that
# write `.ma` files may not (`createNode transform -name "ALL"`). A short flag
# of two commands has the long spelling of each (`-l`, `currentUnit -linear`
# and `lockNode -lock`)
_LONG_FLAGS = {
    "-n": ("-name",),
    "-p": ("-parent",),
    "-uid": ("-uuid",),
    "-r": ("-reference", "-relative"),
    "-rdi": ("-referenceDepthInfo",),
    "-ns": ("-namespace",),
    "-dns": ("-defaultNamespace",),
    "-rpr": ("-renamingPrefix",),
    "-dr": ("-deferReference",),
    "-rfn": ("-referenceNode",),
    "-op": ("-options",),
    "-typ": ("-type",),
    "-na": ("-nextAvailable",),
    "-ne": ("-noExpand",),
    "-add": ("-addObject",),
    "-nt": ("-nodeType",),
    "-v": ("-value",),
    "-l": ("-linear", "-lock"),
    "-lu": ("-lockUnpublished",),
    "-a": ("-angle",),
    "-t": ("-time",),
    "-nc": ("-noConnections",),
    "-s": ("-shared", "-shape"),
    "-fmt": ("-format",),
    "-as": ("-asString",),
    "-scn": ("-scene",),
    "-shd": ("-sharedNodes",),
    "-srf": ("-sharedReferenceFile",),
}
# `setAttr` flags before the attribute, short spelling > long one. `-av` has no value
_SETATTR_FLAGS = {
    "-l": "-lock",
    "-k": "-keyable",
    "-cb": "-channelBox",
    "-s": "-size",
    "-ch": "-capacityHint",
    "-av": "-alteredValue",
}
_TYPE_FLAG = ("-typ", "-type")
# `addAttr` flags, short spelling > long one
_ADDATTR_FLAGS = {
    "-ln": "-longName",
    "-sn": "-shortName",
    "-nn": "-niceName",
    "-at": "-attributeType",
    "-dt": "-dataType",
    "-dv": "-defaultValue",
    "-min": "-minValue",
    "-max": "-maxValue",
    "-smn": "-softMinValue",
    "-smx": "-softMaxValue",
    "-en": "-enumName",
    "-p": "-parent",
    "-nc": "-numberOfChildren",
    "-m": "-multi",
    "-im": "-indexMatters",
    "-k": "-keyable",
    "-h": "-hidden",
    "-s": "-storable",
    "-r": "-readable",
    "-w": "-writable",
    "-ci": "-cachedInternally",
    "-is": "-internalSet",
    "-uac": "-usedAsColor",
    "-uaf": "-usedAsFilename",
    "-uap": "-usedAsProxy",
    "-dcb": "-disconnectBehaviour",
    "-ct": "-category",
}
# addAttr flags that are on when no value follows
_ADDATTR_SWITCHES = ("-m", "-uaf", "-uac", "-uap")
_BOOLEAN_WORDS = ("true", "false", "on", "off", "yes", "no", "1", "0")
# Value kind of `addAttr -at` types, named as in attribute specs
_ADDED_KINDS = dict(ADDED_TYPES.values())


def _is_flag(token: Token, flag: str) -> bool:
    """Whether `token` is `flag`, in its short or long spelling."""
    return token.text == flag or token.text in _LONG_FLAGS[flag]


def _flag_value(tokens: list[Token], flag: str) -> int | None:
    """Position of the token after `flag`, or None."""
    for position, token in enumerate(tokens[:-1]):
        if _is_flag(token, flag):
            return position + 1
    return None


def _flag_text(document: Document, tokens: list[Token], flag: str) -> str | None:
    """The text of the value after `flag`, or None."""
    position = _flag_value(tokens, flag)
    return None if position is None else document.read(tokens[position].text)


def _has_flag(document: Document, index: int, flag: str) -> bool:
    return any(_is_flag(t, flag) for t in document.tokens(index))


def _literal(document: Document, text: str, quoted: bool = True) -> str:
    """Token text for `text`: a string literal (or a bare word), in the file's code page."""
    return document.encode(quote(text) if quoted else bare_word(text))


def _raw(document: Document, token: str) -> str:
    """The text of a token with its escapes kept, as Maya keeps the keys
    and values of `fileInfo`."""
    return document.decode(token[1:-1] if token.startswith('"') else token)


def _short_flag(text: str, flags: dict[str, str]) -> str | None:
    """The short spelling of the flag `text` spells among `flags`, or None."""
    if text in flags:
        return text
    for short, long in flags.items():
        if text == long:
            return short
    return None


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


class SetAttr:
    """A `setAttr` statement read by token position. `flags` holds the
    flags before the attribute by short spelling, with the position of their
    value, or of the flag itself for `-av`, and `unknown` the other words
    there."""

    def __init__(self, document: Document, tokens: list[Token]) -> None:
        self._document = document
        self.tokens = tokens
        self.flags: dict[str, int] = {}
        self.unknown: list[str] = []
        # Maya writes the type after the attribute, scripts may write it before
        self._type_position: int | None = None
        position = 1
        while position < len(tokens) and not tokens[position].text.startswith('"'):
            text = tokens[position].text
            flag = _short_flag(text, _SETATTR_FLAGS)
            if text in _TYPE_FLAG and position + 1 < len(tokens):
                self._type_position = position + 1
                position += 2
                continue
            if flag == "-av":
                self.flags[flag] = position
            elif (
                flag is not None
                and position + 1 < len(tokens)
                and not tokens[position + 1].text.startswith('"')
            ):
                position += 1
                self.flags[flag] = position
            else:
                self.unknown.append(text)
            position += 1
        if position >= len(tokens):
            raise ValueError("setAttr with no attribute")
        self.name_position = position
        """Position of the attribute, the first string."""
        text = document.read(tokens[position].text)
        if not text.startswith("."):
            raise ValueError(f"setAttr {text!r} names no attribute of its node")
        self.name = text[1:]
        check_path(self.name)

    def state(self, flag: str) -> bool | None:
        """The on or off state of `-l`, `-k` or `-cb`, None when not stated."""
        position = self.flags.get(flag)
        return None if position is None else bool(number(self.tokens[position].text))

    @property
    def flags_only(self) -> bool:
        """Whether the statement has no type and no value."""
        return self._type_position is None and self.name_position + 1 == len(
            self.tokens
        )

    def value_type(self) -> str | None:
        """The `-type` of the value, the first one given, None for numbers."""
        position = self._type_position
        if position is None:
            for at in range(self.name_position + 1, len(self.tokens) - 1):
                if self.tokens[at].text in _TYPE_FLAG:
                    position = at + 1
                    break
        if position is None:
            return None
        return self._document.read(self.tokens[position].text)

    def value(self) -> tuple[str | None, list[int]]:
        """The `-type` of the value and the positions of its tokens."""
        tokens = self.tokens
        positions = []
        position = self.name_position + 1
        while position < len(tokens):
            if tokens[position].text in _TYPE_FLAG and position + 1 < len(tokens):
                position += 2
                continue
            positions.append(position)
            position += 1
        return self.value_type(), positions


class AddAttr:
    """The flags of an `addAttr` statement by short spelling, each with the
    texts that follow it, an empty text when none does. `unknown` holds the
    words that are not `addAttr` flags."""

    def __init__(self, document: Document, tokens: list[Token]) -> None:
        self.values: dict[str, list[str]] = {}
        self.unknown: list[str] = []
        position = 1
        while position < len(tokens):
            flag = _short_flag(tokens[position].text, _ADDATTR_FLAGS)
            if flag is None:
                self.unknown.append(tokens[position].text)
                position += 1
                continue
            following = (
                tokens[position + 1].text if position + 1 < len(tokens) else None
            )
            if (
                following is None
                or following.startswith("-")
                and not _is_number(following)
                or flag in _ADDATTR_SWITCHES
                and following not in _BOOLEAN_WORDS
            ):
                self.values.setdefault(flag, []).append("")
                position += 1
                continue
            self.values.setdefault(flag, []).append(document.read(following))
            position += 2

    @classmethod
    def of(cls, values: dict[str, list[str]]) -> AddAttr:
        """The flags of a statement to come, by short spelling."""
        arguments = cls.__new__(cls)
        arguments.values = values
        arguments.unknown = []
        return arguments

    def text(self, flag: str) -> str | None:
        found = self.values.get(flag)
        return found[-1] if found else None

    def number(self, flag: str) -> float | None:
        text = self.text(flag)
        return None if text is None else number(text)

    def state(self, flag: str, default: bool) -> bool:
        text = self.text(flag)
        if text is None:
            return default
        return text == "" or bool(number(text))


def _record_type(value_type: str | None) -> str:
    """The record type of a value of `-type` `value_type`, empty for numbers."""
    if value_type is None:
        return ""
    return _VALUE_TYPES.get(value_type, value_type)


# `ATTR` type code > `addAttr -at` name, and the reverse
AT_NAMES = {code: types[0] for code, types in sc.ADDED_TYPES.items()}
AT_CODES = {name: code for code, name in AT_NAMES.items()}
# Value tag > `addAttr -dt` and `setAttr -type` name, and the reverse
DT_NAMES = sc.DATA_TYPES
DT_TAGS = sc.DATA_TAGS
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
    for flag, text in (
        (sc.READABLE, "-r false"),
        (sc.WRITABLE, "-w false"),
        (sc.STORABLE, "-s false"),
    ):
        if not attr.has(flag):
            words.append(text)
    if attr.disconnect_behaviour != 2:
        words.append(f"-dcb {attr.disconnect_behaviour}")
    for flag, text in (
        (sc.INTERNAL_SET, "-is true"),
        (sc.CACHED_INTERNALLY, "-ci true"),
        (sc.USED_AS_FILENAME, "-uaf"),
        (sc.HIDDEN, "-h true"),
        (sc.KEYABLE, "-k true"),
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
    if attr.parent is not None:
        words.append(f"-p {quote(attr.parent)}")
    if attr.code in _COMPATIBLE:
        words.append(f"-nc {attr.children}")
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


class MaAttribute(AttributeRecord):
    """A `setAttr` statement."""

    def __init__(self, document: Document, index: int) -> None:
        self._document = document
        self._index = index

    def _parts(self) -> SetAttr:
        return SetAttr(self._document, self._document.tokens(self._index))

    @property
    def name(self) -> str:
        return self._parts().name

    @property
    def type(self) -> str:
        return _record_type(self._parts().value_type())

    def size(self) -> int | None:
        parts = self._parts()
        position = parts.flags.get("-s")
        if position is None or not parts.flags_only:
            return None
        return int(number(parts.tokens[position].text))

    def sparse(self) -> list[list[tuple[int, float]]]:
        parts = self._parts()
        _, positions = parts.value()
        return read_sparse([parts.tokens[p].text for p in positions])

    def get_value(self) -> AttributeValue:
        parts = self._parts()
        tokens = parts.tokens
        value_type, positions = parts.value()
        if value_type is None:
            raise NotImplementedError("numeric values are not decoded yet")
        value_type = _record_type(value_type)
        if value_type in ("STR", "STR#") and not positions:
            raise ValueError(f"no value in setAttr {parts.name}")
        if value_type == "STR":
            return self._document.read(tokens[positions[0]].text)
        if value_type == "STR#":
            return read_strings(self._document, [tokens[p].text for p in positions])
        if value_type == "REFE":
            return read_edits(self._document, [tokens[p].text for p in positions])[0]
        raise NotImplementedError(f"{value_type} values are not decoded yet")

    def set_value(self, value: AttributeValue) -> None:
        parts = self._parts()
        tokens = parts.tokens
        value_type, positions = parts.value()
        record_type = _record_type(value_type)
        if record_type == "STR" and isinstance(value, str):
            self._document.replace_tokens(
                self._index, {positions[0]: _literal(self._document, value)}
            )
        elif record_type == "STR#" and isinstance(value, list):
            count = int(tokens[positions[0]].text)
            replacements = {positions[0]: str(len(value))}
            string_slots = positions[1 : 1 + count]
            for slot, text in zip(string_slots, value):
                replacements[slot] = _literal(self._document, text)
            for slot in string_slots[len(value) :]:
                replacements[slot] = ""
            if len(value) > count:
                last = string_slots[-1] if string_slots else positions[0]
                extra = " ".join(_literal(self._document, t) for t in value[count:])
                replacements[last] = f"{replacements[last]} {extra}"
            self._document.replace_tokens(self._index, replacements)
        elif record_type == "REFE" and isinstance(value, ReferenceEdits):
            edit_texts = [tokens[p].text for p in positions]
            current, slots = read_edits(self._document, edit_texts)
            before, after = current.strings(), value.strings()
            if _edits_layout(current) != _edits_layout(value):
                # Edits came, went or moved, the whole value is written again,
                # with bare words where the file has some, as Maya wrote them
                # before 2024
                bare = any(not quoted for _, quoted in slots)
                words = edits_words(value, "2022" if bare else "2024")
                words = self._document.encode(words)
                text = self._document.statement(self._index)
                first, last = tokens[positions[0]], tokens[positions[-1]]
                rewritten = text[: first.start] + words + text[last.end :]
                self._document.replace(self._index, rewritten)
                return
            self._document.replace_tokens(
                self._index,
                {
                    positions[slot]: _literal(self._document, new, quoted)
                    for (slot, quoted), old, new in zip(slots, before, after)
                    if old != new
                },
            )
        else:
            raise TypeError(
                f"cannot store {type(value).__name__} in a {record_type or 'numeric'} value"
            )

    def get_number(self) -> float:
        parts = self._parts()
        value_type, positions = parts.value()
        if value_type is not None or len(positions) != 1:
            raise NotImplementedError("only single values are decoded")
        return number(parts.tokens[positions[0]].text)

    @property
    def flags(self) -> RecordFlags:
        parts = self._parts()
        return RecordFlags(parts.state("-l"), parts.state("-k"), parts.state("-cb"))

    def set_flags(self, flags: RecordFlags) -> None:
        parts = self._parts()
        replacements = {}
        command = parts.tokens[0].text
        # Maya keeps a lock off a size-only statement, in a statement of its own
        size_only = "-s" in parts.flags and parts.flags_only
        for flag, state in (
            ("-l", None if size_only else flags.locked),
            ("-k", flags.keyable),
            ("-cb", flags.channel_box),
        ):
            if state is None:
                continue
            text = "on" if state else "off"
            position = parts.flags.get(flag)
            if position is None:
                command += f" {flag} {text}"
            else:
                replacements[position] = text
        if command != parts.tokens[0].text:
            replacements[0] = command
        if replacements:
            self._document.replace_tokens(self._index, replacements)

    def numbers(self, kinds: Sequence[str | None]) -> Numbers:
        parts = self._parts()
        value_type, positions = parts.value()
        if not positions or value_type not in _NUMBER_TYPES:
            return None
        tokens = parts.tokens
        values = []
        found = []
        for i, position in enumerate(positions):
            try:
                values.append(number(tokens[position].text))
            except ValueError:
                return None
            found.append(kinds[i % len(kinds)] if kinds else None)
        return values, found

    def set_number(self, position: int, kind: str | None, value: float) -> None:
        _, positions = self._parts().value()
        text = number_literal(value, boolean=kind == "bool")
        self._document.replace_tokens(self._index, {positions[position]: text})

    def data(self) -> DataValue | None:
        parts = self._parts()
        value_type, positions = parts.value()
        tokens = parts.tokens
        texts = [tokens[p].text for p in positions]
        if value_type == "matrix":
            return read_matrix(texts)
        if value_type not in sc.ARRAY_SIZES:
            return None
        size = sc.ARRAY_SIZES[value_type]
        values = read_array(texts, size)
        if value_type == "floatArray":
            values = [float32_or_infinity(value) for value in values]
        return values if size == 1 else group_numbers(values, size)

    def components(self) -> list[str] | None:
        parts = self._parts()
        value_type, positions = parts.value()
        if value_type != "componentList":
            return None
        texts = [parts.tokens[p].text for p in positions]
        return read_strings(self._document, texts)

    def mentions(self, text: str) -> bool:
        return self._document.contains(self._index, self._document.encode(text))


def _read_lattice(document: Document, texts: list[str], linear: float) -> geo.Lattice:
    # Lattice points are in the lattice's own normalised space, with no unit
    return read_lattice(texts)


# The `cc` values of shapes, by `setAttr -type`
_GEOMETRY_READERS = {
    "nurbsCurve": read_curve,
    "nurbsSurface": read_surface,
    "lattice": _read_lattice,
}


class MaNode(NodeRecord):
    """A `createNode` (or `select -ne`) statement and the statements after it."""

    internal_units = False

    def __init__(
        self, document: Document, index: int, body: Sequence[int], storage: MaScene
    ) -> None:
        self._document = document
        self._index = index
        # The node's statements after the first, a list once the node was
        # added or moved
        self._body = body
        self._storage = storage
        self._tokens_cache: list[Token] | None = None
        # addAttr statements added to the node, after its other ones
        self._attributes: list[int] = []
        # setAttr statements added to the node, after its last one
        self._added: list[int] = []
        # A lockNode statement added to the node, which stays its last one
        self._lock: int | None = None

    def _tokens(self) -> list[Token]:
        if self._tokens_cache is None:
            self._tokens_cache = self._document.tokens(self._index)
        return self._tokens_cache

    def _statements(self) -> list[int]:
        """Indices of the node's own statements, added ones included."""
        found = list(self._body) + self._attributes
        found += self._added
        return found if self._lock is None else found + [self._lock]

    def _flag(self, flag: str) -> str | None:
        return _flag_text(self._document, self._tokens(), flag)

    def _replace_flag(self, flag: str, value: str) -> None:
        position = _flag_value(self._tokens(), flag)
        if position is None:
            raise ValueError(f"{self.name} has no {flag} to change")
        self._document.replace_tokens(
            self._index, {position: _literal(self._document, value)}
        )
        self._tokens_cache = None

    @property
    def is_default(self) -> bool:
        return self._document.command(self._index) == "select"

    @property
    def shared(self) -> bool:
        return not self.is_default and _has_flag(self._document, self._index, "-s")

    @property
    def name(self) -> str:
        if self.is_default:
            # `select -ne :time1;`
            return self._tokens()[-1].text.lstrip(":")
        name = self._flag("-n")
        return name if name is not None else ""

    def set_name(self, value: str) -> None:
        self._replace_flag("-n", value)

    @property
    def parent_name(self) -> str | None:
        return None if self.is_default else self._flag("-p")

    def set_parent_name(self, value: str | None) -> None:
        document = self._document
        self._storage._count_parent(self.parent_name, -1)
        self._storage._count_parent(value, 1)
        position = _flag_value(self._tokens(), "-p")
        if value is None:
            if position is not None:
                document.remove_tokens(self._index, position - 1, position)
        elif position is None:
            # After the name, where Maya writes it
            named = _flag_value(self._tokens(), "-n")
            if named is None:
                raise ValueError("createNode with no name")
            name = self._tokens()[named].text
            parent = _literal(document, value)
            document.replace_tokens(self._index, {named: f"{name} -p {parent}"})
        else:
            document.replace_tokens(self._index, {position: _literal(document, value)})
        self._tokens_cache = None

    @property
    def type_name(self) -> str:
        if self.is_default:
            return DEFAULT_NODES.get(self.name, "")
        tokens = self._tokens()
        if len(tokens) < 2:
            raise ValueError("createNode with no node type")
        return tokens[1].text

    @property
    def type_id(self) -> int | None:
        return None if self.is_default else TYPE_IDS.get(self.type_name)

    @property
    def uuid(self) -> str | None:
        for index in self._body:
            if self._document.command(index) == "rename":
                tokens = self._document.tokens(index)
                position = _flag_value(tokens, "-uid")
                if position is not None:
                    return self._document.read(tokens[position].text)
        return None

    @property
    def is_dag(self) -> bool:
        if self.is_default:
            return False
        if self.parent_name is not None:
            return True
        node_type = self.type_name
        if node_type in PARENT_TYPES or node_type in (
            "containerBase",
            "entity",
            "dagNode",
        ):
            return "dagNode" in type_chain(node_type)
        # A plugin type unknown to the schema tables: DAG if something is under it
        return self._storage._parent_names()[self.name] > 0

    @property
    def is_transform(self) -> bool:
        return not self.is_default and "transform" in type_chain(self.type_name)

    def _lock_statement(self) -> int | None:
        """The last `lockNode` statement of the node."""
        found = None
        for index in self._statements():
            if self._document.command(index) == "lockNode":
                found = index
        return found

    @property
    def locked(self) -> bool:
        index = self._lock_statement()
        if index is None:
            return False
        # `lockNode -l 1`, and `lockNode` alone locks too
        return _flag_text(self._document, self._document.tokens(index), "-l") != "0"

    def set_locked(self, value: bool) -> None:
        if self.is_default:
            raise NotImplementedError("Maya does not store the lock of a default node")
        document = self._document
        index = self._lock_statement()
        if index is None:
            if value:
                text = document.newline + "lockNode -l 1 ;"
                self._lock = document.insert_after(self._last(True), text)
            return
        position = _flag_value(document.tokens(index), "-l")
        if position is None:
            document.replace_tokens(
                index, {0: "lockNode -l 1" if value else "lockNode -l 0"}
            )
        else:
            document.replace_tokens(index, {position: "1" if value else "0"})

    def add_attribute(self, attr: Attr) -> None:
        document = self._document
        text = " ".join(addattr_words(attr))
        self._storage.check_text(text, False)
        after = self._attributes[-1] if self._attributes else self._named()
        statement = f"{document.newline}\taddAttr {document.encode(text)};"
        self._attributes.append(document.insert_after(after, statement))

    def _addattr(self, long_name: str) -> tuple[int, AddAttr] | None:
        """The `addAttr` statement of an attribute the file adds, with its flags."""
        document = self._document
        for index in self._statements():
            if document.command(index) != "addAttr":
                continue
            arguments = AddAttr(document, document.tokens(index))
            if (arguments.text("-ln") or arguments.text("-sn")) == long_name:
                return index, arguments
        return None

    def add_typed(self, name: str, value_type: str, value: Any) -> AttributeRecord:
        document = self._document
        if value_type == "matrix":
            words = matrix_words(value)
        elif value_type in sc.ARRAY_SIZES:
            words = array_words(value_type, value)
        elif value_type == "componentList":
            words = strings_words(value)
        elif value_type == "stringArray":
            words = document.encode(strings_words(value))
        elif value_type == "dataReferenceEdits":
            words = document.encode(edits_words(value, self._storage.version))
        else:
            raise NotImplementedError(f"storing {value_type} values")
        target = _literal(document, "." + name)
        text = document.newline + f'\tsetAttr {target} -type "{value_type}" {words};'
        index = document.insert_after(self._last(False), text)
        self._added.append(index)
        return MaAttribute(document, index)

    def _alias_statement(self) -> int | None:
        document = self._document
        for index in self._statements():
            if document.command(index) == "setAttr" and document.contains(
                index, '-type "attributeAlias"'
            ):
                return index
        return None

    def aliases(self) -> list[str]:
        index = self._alias_statement()
        if index is None:
            return []
        document = self._document
        statement = SetAttrStatement(document, document.tokens(index))
        return read_strings(document, [token.text for token in statement.values])

    def set_aliases(self, pairs: list[str]) -> None:
        document = self._document
        # Maya 2022 writes aliases as `{"alias","attribute",...}`
        words = strings_words(pairs, self._storage.version[:4] < "2025")
        text = document.newline + f'\tsetAttr ".aal" -type "attributeAlias" {words};'
        index = self._alias_statement()
        if not pairs:
            if index is not None:
                self._drop(index)
        elif index is not None:
            document.replace(index, text)
        else:
            self._added.append(document.insert_after(self._last(False), text))

    def drop_geometry(self) -> None:
        document = self._document
        for index in list(self._statements()):
            if document.command(index) != "setAttr":
                continue
            name = SetAttrStatement(document, document.tokens(index)).name
            root = root_name(name)
            data = ".uvsp" in name or ".clsp" in name
            if root in MESH_ATTRIBUTES or root in ("pt", "cc", "cp") or data:
                self._drop(index)

    def add_sparse(self, name: str, elements: list[list[tuple[int, float]]]) -> None:
        document = self._document
        words = sparse_words(elements, number_literal)
        text = document.newline + f"\tsetAttr {_literal(document, '.' + name)} {words};"
        self._added.append(document.insert_after(self._last(False), text))

    def add_size(self, name: str, count: int) -> None:
        document = self._document
        text = document.newline + f'\tsetAttr -s {count} ".{name}";'
        self._added.append(document.insert_after(self._last(False), text))

    def set_geometry(self, geometry: Geometry) -> None:
        linear = self._storage.units.centimetres
        if isinstance(geometry, geo.NurbsCurve):
            words = '-type "nurbsCurve" ' + curve_words(geometry, linear)
        elif isinstance(geometry, geo.NurbsSurface) and geometry.trim == b"N":
            words = '-type "nurbsSurface" ' + surface_words(geometry, linear)
        elif isinstance(geometry, geo.Lattice):
            words = '-type "lattice" ' + lattice_words(geometry)
        else:
            raise NotImplementedError(f"storing {type(geometry).__name__} geometry")
        document = self._document
        text = document.newline + '\tsetAttr ".cc" ' + words + ";"
        for index in self._statements():
            if document.command(index) != "setAttr":
                continue
            statement = SetAttrStatement(document, document.tokens(index))
            if statement.name == "cc":
                document.replace(index, text)
                return
        self._added.append(document.insert_after(self._last(False), text))

    def set_mesh(
        self, mesh: geo.Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        document = self._document
        found = []
        parts = MeshStatements()
        places: dict[str, list[int]] = {}
        for index in self._statements():
            if document.command(index) != "setAttr":
                continue
            statement = SetAttrStatement(document, document.tokens(index))
            parts.add(statement)
            places.setdefault(split_range(statement.name)[0], []).append(index)
            if statement.name.startswith("fc["):
                found.append((first_index(statement), index, statement))
        if not found:
            raise NotImplementedError("a mesh with no stored faces")
        linear = self._storage.units.centimetres
        if [v * linear for v in parts.numbers("vt", 3)] != mesh.points:
            points = [v / linear for v in mesh.points]
            self._write_numbers(places["vt"], "vt", points, 3)
        edges: list[float] = []
        for first, second in zip(mesh.edges[::2], mesh.edges[1::2]):
            edges += [first & ~geo.HARD, second, 0 if first & geo.HARD else 1]
        if parts.numbers("ed", 3) != edges:
            self._write_numbers(places["ed"], "ed", edges, 3)
        for uv_index, uv_set in zip(uv_indices, mesh.uv_sets):
            base = f"uvst[{uv_index}].uvsp"
            if parts.numbers(base, 2) != uv_set[1]:
                self._write_numbers(places[base], base, uv_set[1], 2)
        found.sort()
        faces = poly_faces_words(mesh, list(uv_indices), list(colour_indices))
        texts = [word for face in faces for word in face]
        words: list[str] = []
        for _, _, statement in found:
            words += [token.text for token in statement.values]
        if words == texts:
            self._sets_before_geometry()
            return
        # One statement of every face, which Maya reads as it reads its own
        target = quote(f".fc[0:{len(faces) - 1}]")
        head = f"\tsetAttr -s {len(faces)} -ch {len(mesh.faces)} {target}"
        text = document.newline + head + ' -type "polyFaces" ' + " ".join(texts) + ";"
        document.replace(found[0][1], text)
        for _, index, _ in found[1:]:
            document.remove(index)
        self._sets_before_geometry()

    def _write_numbers(
        self, places: list[int], base: str, numbers: list[float], size: int
    ) -> None:
        """Write the numbers of a ranged attribute in one statement in place
        of those at `places`."""
        document = self._document
        count = len(numbers) // size
        target = quote(f".{base}{index_text(0, count - 1)}")
        kind = ' -type "float2"' if size == 2 else ""
        words = " ".join(float_literal(value) for value in numbers)
        text = f"\tsetAttr -s {count} {target}{kind} {words};"
        document.replace(places[0], document.newline + text)
        for index in places[1:]:
            document.remove(index)

    def _sets_before_geometry(self) -> None:
        """Move the colour set records that come after the mesh's geometry to
        before it, since Maya gives faces the colours of the sets it read."""
        document = self._document
        previous = self._index
        first = None
        moving = []
        for index in self._statements():
            if document.command(index) != "setAttr":
                if first is None:
                    previous = index
                continue
            name = SetAttrStatement(document, document.tokens(index)).name
            root = root_name(name)
            if first is None and root in MESH_ATTRIBUTES:
                first = index
            elif first is None:
                previous = index
            elif root in ("clst", "ccls"):
                moving.append(index)
        moved = []
        for index in moving:
            text = document.statement(index)
            self._drop(index)
            previous = document.insert_after(previous, text)
            moved.append(previous)
        self._added[:0] = moved

    def add_mesh(
        self, mesh: geo.Mesh, uv_indices: list[int], colour_indices: list[int]
    ) -> None:
        document = self._document
        linear = self._storage.units.centimetres
        uvs: list[int | None] = list(uv_indices)
        colours: list[int | None] = list(colour_indices)
        for statement in mesh_statements(["setAttr"], mesh, linear, uvs, colours):
            text = document.newline + "\t" + statement + ";"
            self._added.append(document.insert_after(self._last(False), text))

    def copy_record(self, record: AttributeRecord, name: str) -> None:
        assert isinstance(record, MaAttribute)  # a record of this storage
        document = self._document
        added = document.insert_after(
            self._last(False), document.statement(record._index)
        )
        parts = SetAttr(document, document.tokens(added))
        replacements = {parts.name_position: _literal(document, "." + name)}
        document.replace_tokens(added, replacements)
        self._added.append(added)

    def copy_records(self, source: NodeRecord) -> None:
        assert isinstance(source, MaNode)  # a record of a `.ma` storage
        document = self._document
        held = source._document
        for index in source._statements():
            if held.command(index) not in ("addAttr", "setAttr"):
                continue
            text = held.statement(index)
            if held.encoding != document.encoding:
                text = document.encode(held.decode(text))
            added = document.insert_after(self._last(False), text)
            self._added.append(added)

    def geometry(self) -> Geometry | None:
        document = self._document
        linear = self._storage.units.centimetres
        mesh = MeshStatements()
        found = False
        for index in self._statements():
            if document.command(index) != "setAttr":
                continue
            statement = SetAttrStatement(document, document.tokens(index))
            if statement.name == "cc" and statement.value_type in _GEOMETRY_READERS:
                texts = [token.text for token in statement.values]
                return _GEOMETRY_READERS[statement.value_type](document, texts, linear)
            found = mesh.add(statement) or found
        return mesh.mesh(document, linear) if found else None

    def added_attr(self, long_name: str) -> Attr | None:
        found = self._addattr(long_name)
        return None if found is None else attr_from_addattr(found[1])

    def rename_records(self, names: Collection[str], new: str) -> None:
        document = self._document
        for index in self._statements():
            if document.command(index) != "setAttr":
                continue
            parts = SetAttr(document, document.tokens(index))
            name = renamed_path(parts.name, names, new)
            if name != parts.name:
                text = _literal(document, f".{name}")
                document.replace_tokens(index, {parts.name_position: text})

    def replace_attribute(self, attr: Attr, old_long: str | None = None) -> None:
        document = self._document
        found = self._addattr(old_long or attr.long_name)
        assert found is not None  # an attribute the file adds
        index = found[0]
        text = " ".join(addattr_words(attr))
        self._storage.check_text(text, False)
        old = document.statement(index)
        lead = old[: old.index("addAttr")]
        document.replace(index, f"{lead}addAttr {document.encode(text)};")

    def remove_attributes(self, long_names: Collection[str]) -> None:
        document = self._document
        for index in self._statements():
            if document.command(index) != "addAttr":
                continue
            arguments = AddAttr(document, document.tokens(index))
            if (arguments.text("-ln") or arguments.text("-sn")) in long_names:
                self._drop(index)

    def remove_records(self, records: Collection[AttributeRecord]) -> None:
        gone = set()
        for record in records:
            assert isinstance(record, MaAttribute)  # a record of this storage
            self._document.remove(record._index)
            gone.add(record._index)
        for added in (self._attributes, self._added):
            added[:] = [index for index in added if index not in gone]

    def _drop(self, index: int) -> None:
        self._document.remove(index)
        for added in (self._attributes, self._added):
            if index in added:
                added.remove(index)

    def _named(self) -> int:
        """The last statement that names the node or one of its attributes.
        Added `addAttr` statements go after it, before the `setAttr` ones."""
        after = self._index
        for index in self._body:
            if self._document.command(index) in ("rename", "addAttr"):
                after = index
        return after

    def _last(self, locks: bool) -> int:
        """The statement the node's next one goes after. Records go before
        a `lockNode`, which Maya reads last, since a locked node refuses
        locks on its attributes."""
        if self._added:
            return self._added[-1]
        index = self._index
        for position in range(len(self._body) - 1, -1, -1):
            index = self._body[position]
            if locks or self._document.command(index) != "lockNode":
                break
            index = self._index
        if self._attributes and index == self._named():
            # Added attributes come right after it
            return self._attributes[-1]
        return index

    def attributes(self) -> list[AttributeRecord]:
        document = self._document
        # Aliases are names, as `ATAL` chunks in a `.mb`, no value
        return [
            MaAttribute(document, index)
            for index in self._statements()
            if document.command(index) == "setAttr"
            and not document.contains(index, '-type "attributeAlias"')
        ]

    def string_attributes(self) -> list[AttributeRecord]:
        document = self._document
        return [
            MaAttribute(document, index)
            for index in self._statements()
            if document.command(index) == "setAttr"
            and (
                document.contains(index, '-type "string"')
                or document.contains(index, '-type "stringArray"')
            )
        ]

    def edit_attributes(self) -> list[AttributeRecord]:
        document = self._document
        return [
            MaAttribute(document, index)
            for index in self._statements()
            if document.command(index) == "setAttr"
            and document.contains(index, '-type "dataReferenceEdits"')
        ]

    def add_record(
        self,
        name: str,
        kind: str,
        kinds: Sequence[str | None],
        value: Sequence[float] | str | None,
        flags: RecordFlags,
        defaults: RecordFlags,
    ) -> AttributeRecord:
        document = self._document
        words = ["setAttr"]
        if flags.locked:
            words.append("-l on")
        if flags.keyable != defaults.keyable:
            words.append("-k on" if flags.keyable else "-k off")
        if flags.channel_box != defaults.channel_box:
            words.append("-cb on" if flags.channel_box else "-cb off")
        words.append(_literal(document, "." + name))
        if isinstance(value, str):
            words += ['-type "string"', _literal(document, value)]
        elif value is not None:
            if kind in _NUMBER_TYPES:
                words.append(f'-type "{kind}"')
            for position, item in enumerate(value):
                number_kind = kinds[position % len(kinds)] if kinds else None
                words.append(number_literal(item, boolean=number_kind == "bool"))
        text = document.newline + "\t" + " ".join(words) + ";"
        index = document.insert_after(self._last(False), text)
        self._added.append(index)
        return MaAttribute(document, index)

    def added_attributes(self) -> list[AddedAttribute]:
        document = self._document
        found = []
        for index in self._statements():
            if document.command(index) != "addAttr":
                continue
            arguments = AddAttr(document, document.tokens(index))
            names = []
            for flag in ("-ln", "-sn"):
                text = arguments.text(flag)
                if text is not None:
                    names.append(text)
            if not names:
                raise ValueError("addAttr with no name")
            data_type = arguments.text("-dt")
            if data_type is not None:
                kind = data_type if data_type in DATA_KINDS else "data"
            else:
                attribute_type = arguments.text("-at") or "double"
                kind = _ADDED_KINDS.get(attribute_type, "other")
            behaviour = arguments.number("-dcb")
            # Maya writes both names, a script may write one for both
            found.append(
                AddedAttribute(
                    names[0],
                    names[-1],
                    arguments.state("-uaf", False),
                    kind,
                    arguments.text("-p"),
                    arguments.state("-m", False),
                    arguments.state("-k", False),
                    arguments.state("-s", True),
                    arguments.number("-dv"),
                    arguments.state("-h", False),
                    arguments.state("-r", True),
                    arguments.state("-w", True),
                    arguments.state("-uac", False),
                    arguments.text("-en"),
                    arguments.number("-min"),
                    arguments.number("-max"),
                    arguments.number("-smn"),
                    arguments.number("-smx"),
                    data_type,
                    arguments.state("-im", True),
                    2 if behaviour is None else int(behaviour),
                    arguments.text("-nn"),
                    tuple(arguments.values.get("-ct", ())),
                    arguments.state("-uap", False),
                )
            )
        return found


# What a `file` statement calls the name the nodes of a reference take
_REFERENCE_FLAGS = {
    RENAMING_PREFIX: "-rpr",
    NAMESPACE: "-ns",
    DEFAULT_NAMESPACE: "-dns -rpr",
}


def reference_words(reference: ReferenceChunk, with_depth: bool) -> str:
    """The `file -rdi` statement of a reference, or its `file -r` one."""
    words = ["file", f"-rdi {reference.depth}" if with_depth else "-r"]
    words.append(f"{_REFERENCE_FLAGS[reference.flag]} {quote(reference.namespace)}")
    if reference.deferred or not with_depth:
        words.append("-dr 1")
    words.append(f"-rfn {quote(reference.node)}")
    if reference.options:
        words.append(f"-op {quote(reference.options)}")
    for kind in reference.shared:
        words.append(f"-shd {quote(SHARED_NODES[kind])}")
    if reference.shared_file:
        words.append("-srf")
    words += [f"-typ {quote(reference.file_type)}", quote(reference.path)]
    return " ".join(words)


class MaReference(ReferenceRecord):
    """A `file -rdi` statement; depth 1 also has a `file -r` statement."""

    def __init__(self, document: Document, index: int, storage: MaScene) -> None:
        self._document = document
        self._index = index
        self._storage = storage

    def _value(self, flag: str) -> str | None:
        return _flag_text(self._document, self._document.tokens(self._index), flag)

    def value(self) -> ReferenceChunk:
        flag = RENAMING_PREFIX
        if self._value("-ns") is not None:
            flag = NAMESPACE
        elif _has_flag(self._document, self._index, "-dns"):
            flag = DEFAULT_NAMESPACE
        shared = []
        tokens = self._document.tokens(self._index)
        for token, value in zip(tokens, tokens[1:]):
            if _is_flag(token, "-shd"):
                shared.append(SHARED_NODES.index(self._document.read(value.text)))
        return ReferenceChunk(
            self.depth,
            self.path,
            self.namespace,
            flag,
            self.deferred,
            self.node,
            self.options,
            self.file_type,
            tuple(shared),
            _has_flag(self._document, self._index, "-srf"),
        )

    def _top_statements(self) -> list[int]:
        """The `file -r` statements of the reference."""
        if self.depth != 1:
            return []
        node = self.node
        top = self._storage._top_references
        return [i for i in top if _rfn(self._document, i) == node]

    def store(self, value: ReferenceChunk) -> None:
        document = self._document
        value = value._replace(depth=self.depth)
        for text in (value.path, value.namespace, value.node, value.options):
            self._storage.check_text(text, False)
        for index in [self._index, *self._top_statements()]:
            start = document.tokens(index)[0].start
            words = document.encode(reference_words(value, index == self._index))
            document.replace(index, f"{document.statement(index)[:start]}{words};")

    @property
    def path(self) -> str:
        return self._document.read(self._document.tokens(self._index)[-1].text)

    def set_path(self, value: str) -> None:
        indices = [self._index, *self._top_statements()]
        file_type = file_type_for(value, self.file_type)
        for index in indices:
            tokens = self._document.tokens(index)
            replacements = {len(tokens) - 1: _literal(self._document, value)}
            position = _flag_value(tokens, "-typ")
            if position is not None:
                replacements[position] = _literal(self._document, file_type)
            self._document.replace_tokens(index, replacements)

    @property
    def namespace(self) -> str:
        return self._value("-ns") or self._value("-rpr") or ""

    @property
    def prefixed(self) -> bool:
        return self._value("-ns") is None and self._value("-rpr") is not None

    @property
    def node(self) -> str:
        return _rfn(self._document, self._index)

    @property
    def depth(self) -> int:
        value = self._value("-rdi")
        return 1 if value is None else int(value)

    @property
    def deferred(self) -> bool:
        return self._value("-dr") == "1"

    @property
    def file_type(self) -> str:
        return self._value("-typ") or ""

    @property
    def options(self) -> str:
        """The `-op` string, empty on deferred references."""
        return self._value("-op") or ""


def _rfn(document: Document, index: int) -> str:
    tokens = document.tokens(index)
    position = _flag_value(tokens, "-rfn")
    return "" if position is None else document.read(tokens[position].text)


class MaConnection(ConnectionRecord):
    """`connectAttr "source" "destination" [-na] ...`."""

    def __init__(self, document: Document, index: int) -> None:
        self._document = document
        self._index = index

    def _strings(self) -> list[int]:
        tokens = self._document.tokens(self._index)
        found = [i for i, t in enumerate(tokens) if t.text.startswith('"')][:2]
        if len(found) < 2:
            raise ValueError("connectAttr with no destination")
        return found

    @property
    def source(self) -> str:
        return self._document.read(
            self._document.tokens(self._index)[self._strings()[0]].text
        )

    @property
    def destination(self) -> str:
        return self._document.read(
            self._document.tokens(self._index)[self._strings()[1]].text
        )

    @property
    def next_available(self) -> bool:
        return _has_flag(self._document, self._index, "-na")

    @property
    def locked(self) -> bool:
        if not self._document.contains(self._index, " -l"):
            return False
        position = _flag_value(self._document.tokens(self._index), "-l")
        if position is None:
            return False
        return bool(number(self._document.tokens(self._index)[position].text))

    def set_plugs(self, source: str, destination: str) -> None:
        first, second = self._strings()
        self._document.replace_tokens(
            self._index,
            {
                first: _literal(self._document, source),
                second: _literal(self._document, destination),
            },
        )

    def set_next_available(self, value: bool) -> None:
        document = self._document
        words = [token.text for token in document.tokens(self._index)]
        words = [word for word in words if word not in ("-na", "-nextAvailable")]
        if value:
            words.append("-na")
        document.replace(self._index, f"{document.newline}{' '.join(words)};")

    def set_locked(self, value: bool) -> None:
        document = self._document
        tokens = document.tokens(self._index)
        words = [token.text for token in tokens]
        position = _flag_value(tokens, "-l")
        if position is not None:
            del words[position - 1 : position + 1]
        if value:
            words.append("-l on")
        document.replace(self._index, f"{document.newline}{' '.join(words)};")

    def mentions(self, text: str) -> bool:
        return self._document.contains(self._index, self._document.encode(text))


class MaInstance(InstanceRecord):
    """`parent -s -nc -r -add "child" "parent"`."""

    def __init__(self, document: Document, index: int) -> None:
        self._document = document
        self._index = index

    def _strings(self) -> list[int]:
        tokens = self._document.tokens(self._index)
        return [i for i, t in enumerate(tokens) if t.text.startswith('"')][-2:]

    @property
    def child(self) -> str:
        tokens = self._document.tokens(self._index)
        return self._document.read(tokens[self._strings()[0]].text)

    @property
    def parent(self) -> str:
        tokens = self._document.tokens(self._index)
        return self._document.read(tokens[self._strings()[1]].text)

    def set_names(self, child: str, parent: str) -> None:
        first, second = self._strings()
        self._document.replace_tokens(
            self._index,
            {
                first: _literal(self._document, child),
                second: _literal(self._document, parent),
            },
        )

    def mentions(self, text: str) -> bool:
        return self._document.contains(self._index, self._document.encode(text))


class MaRelationship(RelationshipRecord):
    """`relationship "kind" "node" "plug" ...`."""

    def __init__(self, document: Document, index: int) -> None:
        self._document = document
        self._index = index

    def _values(self) -> list[str]:
        tokens = self._document.tokens(self._index)
        if len(tokens) < 3:
            raise ValueError("relationship with no node")
        return [self._document.read(t.text) for t in tokens[1:]]

    @property
    def kind(self) -> str:
        return self._values()[0]

    @property
    def node(self) -> str:
        return self._values()[1]

    @property
    def plugs(self) -> list[str]:
        return self._values()[2:]

    def set_names(self, node: str, plugs: list[str]) -> None:
        replacements = {2: _literal(self._document, node)}
        replacements.update(
            {3 + i: _literal(self._document, p) for i, p in enumerate(plugs)}
        )
        self._document.replace_tokens(self._index, replacements)

    def mentions(self, text: str) -> bool:
        return self._document.contains(self._index, self._document.encode(text))


class MaScene(SceneStorage):
    """A `.ma` file."""

    extension = ".ma"
    internal_units = False

    def __init__(self, data: bytes) -> None:
        document = self._document = Document(data)
        self.codepage = document.encoding
        self._nodes: list[NodeRecord] = []
        self._references: list[ReferenceRecord] = []
        self._top_references: list[int] = []
        # The `connectAttr` statements as parsed, for the records
        self._connections: list[int] = []
        self._relationships: list[int] = []
        self._instances: list[int] = []
        self._instance_anchors: list[NodeRecord | None] = []
        self._file_info: list[int] = []
        self._requires: list[int] = []
        self._plugins: list[Plugin] | None = None
        self._current_unit: int | None = None
        self._metadata: int | None = None
        # How many nodes name each name as their parent
        self._parents: Counter[str] | None = None
        self._connection_records: list[ConnectionRecord] | None = None
        # The parsed statement added nodes go after
        self._node_anchor: int | None = None
        node_start = None
        for index in range(len(document)):
            command = document.command(index)
            if node_start is not None and command in _NODE_STATEMENTS:
                continue
            if node_start is not None:
                body = range(node_start + 1, index)
                self._nodes.append(MaNode(document, node_start, body, self))
                node_start = None
            if command == "createNode" or (
                command == "select" and _has_flag(document, index, "-ne")
            ):
                node_start = index
            elif command == "file":
                if _has_flag(document, index, "-rdi"):
                    self._references.append(MaReference(document, index, self))
                elif _has_flag(document, index, "-r"):
                    self._top_references.append(index)
            elif command == "connectAttr":
                self._connections.append(index)
            elif command == "relationship":
                self._relationships.append(index)
            elif command == "parent" and _has_flag(document, index, "-add"):
                self._instances.append(index)
                self._instance_anchors.append(self._nodes[-1] if self._nodes else None)
            elif command == "fileInfo":
                self._file_info.append(index)
            elif command == "requires":
                self._requires.append(index)
            elif command == "currentUnit":
                self._current_unit = index
            elif command == "applyMetadata":
                self._metadata = index
        if node_start is not None:
            body = range(node_start + 1, len(document))
            self._nodes.append(MaNode(document, node_start, body, self))

    def _parent_names(self) -> Counter[str]:
        if self._parents is None:
            self._parents = Counter()
            for node in self._nodes:
                parent = node.parent_name
                if parent is not None:
                    self._parents[parent.rsplit("|", 1)[-1]] += 1
        return self._parents

    def _count_parent(self, parent: str | None, change: int) -> None:
        if self._parents is not None and parent is not None:
            self._parents[parent.rsplit("|", 1)[-1]] += change

    @property
    def version(self) -> str:
        for index in self._requires:
            tokens = self._document.tokens(index)
            if len(tokens) > 2 and tokens[1].text == "maya":
                return self._document.read(tokens[2].text)
        return ""

    @property
    def units(self) -> Units:
        if self._current_unit is None:
            return Units()
        tokens = self._document.tokens(self._current_unit)
        names = {}
        for flag, field in (("-l", "linear"), ("-a", "angle"), ("-t", "time")):
            position = _flag_value(tokens, flag)
            if position is not None:
                text = self._document.read(tokens[position].text)
                names[field] = short_unit_name(text)
        return Units(**names)

    def set_file_info(self, key: str, value: str) -> None:
        document = self._document
        self.check_text(key, False)
        self.check_text(value, False)
        literal = document.encode(raw_literal(value))
        for index in self._file_info:
            if _raw(document, document.tokens(index)[1].text) == key:
                document.replace_tokens(index, {2: literal})
                return
        if not self._file_info:
            raise NotImplementedError("a first fileInfo entry")
        words = f"fileInfo {document.encode(raw_literal(key))} {literal};"
        added = document.insert_after(self._file_info[-1], document.newline + words)
        self._file_info.append(added)

    def remove_file_info(self, key: str) -> None:
        document = self._document
        for index in list(self._file_info):
            if _raw(document, document.tokens(index)[1].text) == key:
                document.remove(index)
                self._file_info.remove(index)

    @property
    def file_info(self) -> dict[str, str]:
        info = {}
        for index in self._file_info:
            tokens = self._document.tokens(index)
            if len(tokens) < 3:
                raise ValueError("fileInfo with no value")
            info[_raw(self._document, tokens[1].text)] = _raw(
                self._document, tokens[2].text
            )
        return info

    @property
    def plugins(self) -> list[Plugin]:
        if self._plugins is not None:
            return list(self._plugins)
        plugins = []
        for index in self._requires:
            tokens = self._document.tokens(index)
            if len(tokens) < 3:
                raise ValueError("requires with no plugin version")
            if tokens[1].text == "maya":
                continue
            node_types = [
                self._document.read(tokens[i + 1].text)
                for i, t in enumerate(tokens[:-1])
                if _is_flag(t, "-nt")
            ]
            plugins.append(
                Plugin(
                    self._document.read(tokens[-2].text),
                    self._document.read(tokens[-1].text),
                    node_types,
                    "".join(" " + t.text for t in tokens[1:-2]),
                )
            )
        self._plugins = plugins
        return list(plugins)

    def adopt_plugins(self, source: SceneStorage) -> None:
        document = self._document
        held = {plugin.name: plugin for plugin in self.plugins}
        for plugin in source.plugins:
            requires = plugin.requires
            own = held.get(plugin.name)
            if own is not None:
                requires = merged_requires(own.requires, requires)
                if requires == own.requires:
                    continue
            version = plugin.version if own is None else own.version
            words = [_literal(document, plugin.name), _literal(document, version)]
            text = f"{document.newline}requires{requires} {' '.join(words)};"
            if own is None:
                index = document.insert_after(self._requires[-1], text)
                self._requires.append(index)
                continue
            for index in self._requires:
                tokens = document.tokens(index)
                if document.read(tokens[-2].text) == plugin.name:
                    document.replace(index, text)
        self._plugins = None

    def nodes(self) -> list[NodeRecord]:
        return self._nodes

    def _after_nodes(self) -> tuple[int, int]:
        """Where the next node goes: the parsed statement it is added after,
        the last of the last node the file creates, and its place in the
        records. The statement is chosen once, so that added nodes stay in
        the order they were added."""
        for position in range(len(self._nodes) - 1, -1, -1):
            if not self._nodes[position].is_default:
                break
        else:
            raise NotImplementedError("a first node")
        if self._node_anchor is None:
            last = cast(MaNode, self._nodes[position])
            self._node_anchor = last._index + len(last._body)
        return self._node_anchor, position + 1

    def add_node(
        self,
        node_type: str,
        name: str,
        parent: str | None,
        uuid: str,
        transform: bool,
        shared: bool,
    ) -> NodeRecord:
        document = self._document
        self.check_text(name, False)
        words = ["createNode", _literal(document, node_type, quoted=False)]
        if shared:
            words.append("-s")
        words += ["-n", _literal(document, name)]
        if parent is not None:
            self.check_text(parent, False)
            words += ["-p", _literal(document, parent)]
        anchor, position = self._after_nodes()
        first = f"{document.newline}{' '.join(words)};"
        index = document.append_after(anchor, first)
        named = f'{document.newline}\trename -uid "{uuid}";'
        record = MaNode(document, index, [document.append_after(anchor, named)], self)
        self._nodes.insert(position, record)
        self._count_parent(parent, 1)
        return record

    def add_default(self, name: str) -> NodeRecord:
        document = self._document
        last = self._nodes[-1] if self._nodes else None
        if not isinstance(last, MaNode) or not last.is_default:
            raise NotImplementedError("a first default node")
        after = document.order([last._index, *last._statements()])[-1]
        index = document.insert_after(after, f"{document.newline}select -ne :{name};")
        record = MaNode(document, index, [], self)
        self._nodes.append(record)
        return record

    def remove_nodes(self, records: Collection[NodeRecord]) -> None:
        for record in records:
            assert isinstance(record, MaNode)  # a record of this storage
            self._count_parent(record.parent_name, -1)
            self._document.remove(record._index)
            for index in record._statements():
                self._document.remove(index)
        remove_items(self._nodes, records)

    def move_last(self, records: Sequence[NodeRecord]) -> None:
        document = self._document
        remove_items(self._nodes, records)
        anchor, position = self._after_nodes()
        for record in records:
            assert isinstance(record, MaNode)  # a record of this storage
            indices = document.order([record._index, *record._statements()])
            # A statement removed before has no text left
            texts = [document.statement(index) for index in indices]
            for index in indices:
                document.remove(index)
            moved = [document.append_after(anchor, text) for text in texts if text]
            record._index = moved[0]
            record._body = moved[1:]
            record._attributes = []
            record._added = []
            record._lock = None
            record._tokens_cache = None
        self._nodes[position:position] = records

    def references(self) -> list[ReferenceRecord]:
        return self._references

    def add_reference(
        self, value: ReferenceChunk, after: ReferenceRecord | None
    ) -> ReferenceRecord:
        document = self._document
        for text in (value.path, value.namespace, value.node, value.options):
            self.check_text(text, False)
        references = self._references
        position = len(references)
        if after is not None:
            position = references.index(after) + 1
        top = value.depth == 1

        def add(last: int | None, with_depth: bool) -> int:
            words = document.encode(reference_words(value, with_depth))
            text = f"{document.newline}{words};"
            if last is None:
                return document.insert_first(text)
            return document.insert_after(last, text)

        last = cast(MaReference, references[position - 1])._index if position else None
        record = MaReference(document, add(last, True), self)
        references.insert(position, record)
        if top:
            last = self._top_references[-1] if self._top_references else record._index
            self._top_references.append(add(last, False))
        return record

    def remove_references(self, records: Collection[ReferenceRecord]) -> None:
        for record in records:
            assert isinstance(record, MaReference)  # a record of this storage
            for index in record._top_statements():
                self._document.remove(index)
                self._top_references.remove(index)
            self._document.remove(record._index)
        remove_items(self._references, records)

    def connections(self) -> list[ConnectionRecord]:
        if self._connection_records is None:
            self._connection_records = [
                MaConnection(self._document, i) for i in self._connections
            ]
        return self._connection_records

    def add_connection(
        self, source: str, destination: str, next_available: bool
    ) -> ConnectionRecord:
        document = self._document
        self.check_text(source, False)
        self.check_text(destination, False)
        records = self.connections()
        if not records:
            raise NotImplementedError("a first connection")
        words = f"connectAttr {_literal(document, source)} {_literal(document, destination)}"
        if next_available:
            words += " -na"
        last = cast(MaConnection, records[-1])
        index = document.insert_after(last._index, f"{document.newline}{words};")
        record = MaConnection(document, index)
        records.append(record)
        return record

    def remove_connections(self, records: Collection[ConnectionRecord]) -> None:
        for record in records:
            assert isinstance(record, MaConnection)  # a record of this storage
            self._document.remove(record._index)
        remove_items(self.connections(), records)

    def relationships(self) -> list[RelationshipRecord]:
        return [MaRelationship(self._document, i) for i in self._relationships]

    def add_relationship(
        self, kind: str, node: str, plugs: Sequence[str]
    ) -> RelationshipRecord:
        document = self._document
        for text in (node, *plugs):
            self.check_text(text, False)
        if not self._relationships:
            raise NotImplementedError("a first relationship")
        words = [_literal(document, word) for word in (kind, node, *plugs)]
        statement = f"{document.newline}relationship {' '.join(words)};"
        index = document.insert_after(self._relationships[-1], statement)
        self._relationships.append(index)
        return MaRelationship(document, index)

    def remove_relationship(self, record: RelationshipRecord) -> None:
        assert isinstance(record, MaRelationship)  # a record of this storage
        self._document.remove(record._index)
        self._relationships.remove(record._index)

    def instances(self) -> list[InstanceRecord]:
        return [MaInstance(self._document, i) for i in self._instances]

    def instance_anchors(self) -> list[NodeRecord | None]:
        return list(self._instance_anchors)

    def _instance_place(self, anchor: NodeRecord) -> int:
        """Where a record after the node `anchor` goes among the instance
        records, which stay in file order."""
        order = {id(record): position for position, record in enumerate(self._nodes)}
        mine = order[id(anchor)]
        place = 0
        for position, known in enumerate(self._instance_anchors):
            if known is None or order.get(id(known), -1) <= mine:
                place = position + 1
        return place

    def add_instance(self, child: str, parent: str, after: NodeRecord) -> None:
        document = self._document
        self.check_text(child, False)
        self.check_text(parent, False)
        assert isinstance(after, MaNode)  # a record of this storage
        index = document.order([after._index, *after._statements()])[-1]
        for anchor, known in zip(self._instance_anchors, self._instances):
            if anchor is after:
                index = known
        words = f"parent -s -nc -r -add {_literal(document, child)} {_literal(document, parent)}"
        added = document.insert_after(index, f"{document.newline}{words};")
        place = self._instance_place(after)
        self._instances.insert(place, added)
        self._instance_anchors.insert(place, after)

    def remove_instances(self, records: Collection[InstanceRecord]) -> None:
        for record in records:
            assert isinstance(record, MaInstance)  # a record of this storage
            self._document.remove(record._index)
            spot = self._instances.index(record._index)
            del self._instances[spot]
            del self._instance_anchors[spot]

    def move_instances_last(self, records: Sequence[InstanceRecord]) -> None:
        document = self._document
        anchor, position = self._after_nodes()
        last = self._nodes[position - 1]
        for record in records:
            assert isinstance(record, MaInstance)  # a record of this storage
            text = document.statement(record._index)
            self.remove_instances([record])
            index = document.append_after(anchor, text)
            place = self._instance_place(last)
            self._instances.insert(place, index)
            self._instance_anchors.insert(place, last)

    def metadata(self) -> str | None:
        if self._metadata is None:
            return None
        tokens = self._document.tokens(self._metadata)
        position = _flag_value(tokens, "-v")
        return None if position is None else self._document.read(tokens[position].text)

    def set_metadata(self, text: str) -> None:
        assert self._metadata is not None  # only called after metadata() found a table
        position = _flag_value(self._document.tokens(self._metadata), "-v")
        assert position is not None
        self._document.replace_tokens(
            self._metadata, {position: _literal(self._document, text)}
        )

    def check_adoption(self, source: SceneStorage) -> None:
        super().check_adoption(source)
        assert isinstance(source, MaScene)
        self._document.check_adoption(source._document)

    def check_text(self, text: str, path: bool) -> None:
        super().check_text(text, path)
        # Every string of a `.ma` is written in the code page
        try:
            self._document.encode(text)
        except UnicodeEncodeError:
            raise ValueError(
                f"{text!r} has characters code page {self.codepage} cannot hold"
            ) from None

    def swap_strings(self, replacer: Replacer) -> None:
        document = self._document
        # New token texts by statement, written once every one is checked
        pending: dict[int, dict[int, str]] = {}

        def store(index: int, position: int, text: str) -> None:
            token = document.tokens(index)[position].text
            if text != document.read(token):
                self.check_text(text, False)
                literal = _literal(document, text, token.startswith('"'))
                pending.setdefault(index, {})[position] = literal

        def swap(index: int, position: int, rule: Callable[[str], str]) -> str:
            new = rule(document.read(document.tokens(index)[position].text))
            store(index, position, new)
            return new

        for index in self._file_info:
            tokens = document.tokens(index)
            if len(tokens) < 3:
                raise ValueError("fileInfo with no value")
            # Keys and values are stored with their escapes, in both formats
            for position in (1, 2):
                old = _raw(document, tokens[position].text)
                new = replacer.text(old)
                if new != old:
                    self.check_text(new, False)
                    literal = document.encode(raw_literal(new))
                    pending.setdefault(index, {})[position] = literal
        references = [r._index for r in cast(List[MaReference], self._references)]
        for index in references + self._top_references:
            tokens = document.tokens(index)
            path = swap(index, len(tokens) - 1, replacer.text)
            for flag in ("-ns", "-rpr", "-rfn", "-op"):
                position = _flag_value(tokens, flag)
                if position is not None:
                    swap(index, position, replacer.text)
            position = _flag_value(tokens, "-typ")
            if position is not None:
                file_type = document.read(tokens[position].text)
                store(index, position, file_type_for(path, file_type))
        nodes = cast(List[MaNode], self._nodes)
        value_types: Collection[str] = _VALUE_TYPES
        if replacer.names_only:
            value_types = ("dataReferenceEdits",) if replacer.in_edits else ()
        for node in nodes:
            if not node.is_default:
                for flag in ("-n", "-p"):
                    position = _flag_value(node._tokens(), flag)
                    if position is not None:
                        swap(node._index, position, replacer.node)
            for index in node._statements() if value_types else ():
                if document.command(index) != "setAttr":
                    continue
                if not any(document.contains(index, f'"{t}"') for t in value_types):
                    continue
                parts = SetAttr(document, document.tokens(index))
                value_type, positions = parts.value()
                texts = [parts.tokens[p].text for p in positions]
                if value_type == "string":
                    if not positions:
                        raise ValueError(f"no value in setAttr {parts.name}")
                    swap(index, positions[0], replacer.text)
                elif value_type == "stringArray":
                    read_strings(document, texts)
                    for position in positions[1:]:
                        swap(index, position, replacer.text)
                elif value_type == "dataReferenceEdits":
                    edits, slots = read_edits(document, texts)
                    new_strings = replacer.edits(edits).strings()
                    for (slot, _), text in zip(slots, new_strings):
                        store(index, positions[slot], text)
        for connection in cast(List[MaConnection], self.connections()):
            for position in connection._strings():
                swap(connection._index, position, replacer.plug)
        for index in self._relationships:
            tokens = document.tokens(index)
            if len(tokens) < 3:
                raise ValueError("relationship with no node")
            swap(index, 2, replacer.node)
            for position in range(3, len(tokens)):
                swap(index, position, replacer.plug)
        for index in self._instances:
            for position in MaInstance(document, index)._strings():
                swap(index, position, replacer.node)
        for index, replacements in pending.items():
            document.replace_tokens(index, replacements)
        for node in nodes:
            node._tokens_cache = None
        self._parents = None

    def to_bytes(self) -> bytes:
        return self._document.to_bytes()

    def mark(self) -> tuple[()]:
        # The document keeps what was edited apart
        return ()

    def changes_since(self, mark: tuple[()]) -> dict[int, str]:
        return self._document.edits()

    def bytes_without(self, changes: dict[int, str]) -> bytes | None:
        return self._document.bytes_without(changes)


# The statements of a mesh's geometry, which `.mb` keeps in one `MESH` chunk
MESH_ATTRIBUTES = frozenset(("vt", "ed", "n", "fc", "cd", "cvd", "pd", "hfd"))
_MESH_READS = MESH_ATTRIBUTES | {"uvst", "clst", "cuvs", "ccls", "gtag"}


def _edits_layout(edits: ReferenceEdits) -> list[Any]:
    """What reference edits are but for their texts."""
    layout: list[Any] = []
    for section in edits.sections:
        groups = []
        for _, group in section:
            groups.append([(e.kind, e.side, len(e.strings)) for e in group])
        layout.append(groups)
    return layout


class SetAttrStatement:
    """A `setAttr` statement. Its value type is the one of the range it
    continues when it states none."""

    def __init__(self, document: Document, tokens: list[Token]) -> None:
        parts = SetAttr(document, tokens)
        if parts.unknown:
            raise NotImplementedError(f"setAttr {parts.unknown[0]}")
        self.locked = bool(parts.state("-l"))
        self.altered = "-av" in parts.flags
        self.keyable = parts.state("-k")
        self.channel_box = parts.state("-cb")
        size = parts.flags.get("-s")
        self.size = None if size is None else int(tokens[size].text)
        self.name = parts.name
        self.value_type, positions = parts.value()
        self.values = [tokens[p] for p in positions]

    def first(self) -> Token:
        """The first word of the value."""
        if not self.values:
            raise ValueError(f"no value in setAttr {self.name}")
        return self.values[0]


def first_index(statement: SetAttrStatement) -> int:
    first = split_range(statement.name)[1]
    return 0 if first is None else first


class MeshStatements:
    """The statements of a mesh that `.mb` gathers in its `MESH` chunk, and
    those its UV and colour sets, current sets, tweaks and component tags
    come from."""

    def __init__(self) -> None:
        # By name without its last index (`vt`, `uvst[0].uvsp`), and by name
        self.statements: dict[str, list[SetAttrStatement]] = {}
        self.by_name: dict[str, SetAttrStatement] = {}
        self.tweaked = False

    def add(self, statement: SetAttrStatement) -> bool:
        """Keep the statements the `MESH` chunk is built from. True for those
        it holds, which have no record of their own."""
        name = statement.name
        root = name.split(".")[0].partition("[")[0]
        geometry = root in MESH_ATTRIBUTES
        if root == "pt":
            self.tweaked = True
        if root in _MESH_READS:
            self.statements.setdefault(split_range(name)[0], []).append(statement)
            self.by_name[name] = statement
        return geometry

    def numbers(self, base: str, size: int) -> list[float]:
        """The numbers of a ranged attribute (`vt[0:165]`, ...), by element index."""
        found: dict[int, list[float]] = {}
        for statement in self.statements.get(base, []):
            values = [number(t.text) for t in statement.values]
            found[first_index(statement)] = values[: len(values) - len(values) % size]
        count = 0
        for first, values in found.items():
            count = max(count, first + len(values) // size)
        numbers = [0.0] * (count * size)
        for first, values in found.items():
            numbers[first * size : first * size + len(values)] = values
        return numbers

    def strings(self, document: Document, pattern: str) -> dict[int, str]:
        """Strings of `uvst[i].uvsn`-like statements, by index."""
        found = {}
        for base, statements in self.statements.items():
            match = re.fullmatch(pattern, base)
            if match:
                found[int(match.group(1))] = document.read(statements[-1].first().text)
        return found

    def text(self, document: Document, name: str) -> str | None:
        statement = self.by_name.get(name)
        return None if statement is None else document.read(statement.first().text)

    def block(self, name: str, kind: int) -> geo.ComponentData | None:
        """A `dataPolyComponent` value, `Index_Data <component> <count>`, then
        index and value pairs, or indices alone for faces."""
        statement = self.by_name.get(name)
        if statement is None or not statement.values:
            return None
        return read_component_data([t.text for t in statement.values], kind)

    def faces(
        self, uv_order: list[int], colour_order: list[int]
    ) -> tuple[list[int], list[list[int]], list[list[int]]]:
        """Face words and per set UV and colour indices from the `polyFaces` statements."""
        words: list[str] = []
        for statement in sorted(self.statements.get("fc", []), key=first_index):
            for token in statement.values:
                words.append(token.text)
        return read_poly_faces(words, uv_order, colour_order)

    @property
    def name(self) -> str:
        """The attribute the geometry goes in, `ci` once the shape is tweaked."""
        return "ci" if self.tweaked else "o"

    def mesh(self, document: Document, linear: float) -> geo.Mesh:
        """The geometry, points in centimetres, `linear` the scene's unit in them."""
        points = [v * linear for v in self.numbers("vt", 3)]
        edges: list[int] = []
        numbers = self.numbers("ed", 3)
        for value in numbers:
            if not float(value).is_integer():
                raise ValueError(f"mesh edge word {value}")
        for start in range(0, len(numbers), 3):
            first, second, smooth = (int(v) for v in numbers[start : start + 3])
            edges += [first if smooth else first | geo.HARD, second]
        uv_names = self.strings(document, r"uvst\[(\d+)\]\.uvsn")
        colour_names = self.strings(document, r"clst\[(\d+)\]\.clsn")
        uv_order, colour_order = sorted(uv_names), sorted(colour_names)
        faces, uv_ids, colour_ids = self.faces(uv_order, colour_order)
        uv_sets = []
        for position, index in enumerate(uv_order):
            uvs = self.numbers(f"uvst[{index}].uvsp", 2)
            uv_sets.append((uv_names[index], uvs, uv_ids[position]))
        colour_sets = []
        for position, index in enumerate(colour_order):
            rprt = self.by_name.get(f"clst[{index}].rprt")
            stated = number(rprt.first().text) if rprt else 4.0
            # Alpha, RGB or RGBA
            if stated not in (1.0, 3.0, 4.0):
                raise ValueError(f"colour set representation {stated}")
            representation = int(stated)
            values = self.numbers(f"clst[{index}].clsp", representation)
            colours: list[float] = []
            for start in range(0, len(values), representation):
                colour = values[start : start + representation]
                if representation == 3:
                    colour = colour + [1.0]
                elif representation == 1:
                    colour = [0.0, 0.0, 0.0] + colour
                colours += colour
            ids = colour_ids[position]
            if not colours and all(number < 0 for number in ids):
                # Maya stores no ids for a set with no colours
                ids = []
            colour_sets.append((colour_names[index], representation, colours, ids))
        current_uv = self.text(document, "cuvs")
        current_colour = self.text(document, "ccls")
        uv_list = [uv_names[i] for i in uv_order]
        colour_list = [colour_names[i] for i in colour_order]
        # Maya loads the pin blocks that hold pins onto the sets in turn
        pins: list[geo.ComponentData] = []
        for pin in sorted(self.statements.get("pd", []), key=first_index):
            block = self.block(pin.name, 2)
            if block is not None and len(pins) < len(uv_order):
                pins.append(block)
        tags = []
        tag_names = self.strings(document, r"gtag\[(\d+)\]\.gtagnm")
        for index in sorted(tag_names):
            statement = self.by_name.get(f"gtag[{index}].gtagcmp")
            texts = (
                [document.read(t.text) for t in statement.values[1:]]
                if statement
                else []
            )
            tags.append((tag_names[index], sc.encode_components(texts, True)))
        mesh = geo.Mesh(
            points,
            edges,
            faces,
            self.numbers("n", 3),
            0,
            uv_list.index(current_uv) if current_uv in uv_list else 0,
            uv_sets,
            colour_list.index(current_colour) if current_colour in colour_list else 0,
            colour_sets,
            self.block("cd", 2),
            self.block("cvd", 3),
            self.block("hfd", 1),
            pins,
            geo.encode_tags(tags),
        )
        return mesh
