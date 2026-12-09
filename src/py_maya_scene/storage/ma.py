"""Scene records over a Maya ASCII (`.ma`) statement list.

Only the statements py_maya_scene interprets are tokenized, lazily; edits replace
single tokens, so the rest of a statement keeps Maya's own layout.
"""

from __future__ import annotations

from typing import Callable, List, Sequence, cast

from ..ascii import Document, Token
from ..ascii.values import (
    ARRAY_SIZES,
    read_array,
    read_edits,
    read_matrix,
    read_strings,
)
from ..attribute_paths import check_path
from ..binary.scene_chunks import (
    ADDED_TYPES,
    COMPOUND_TAGS,
    DATA_KINDS,
    AddedAttribute,
    DataValue,
    ReferenceEdits,
    group_numbers,
)
from ..data.node_types import DEFAULT_NODES, PARENT_TYPES
from ..mel import bare_word, number, number_literal, quote
from ..resolvers.file_attributes import type_chain
from ..resolvers.schema import TYPE_IDS
from ..units import Units, short_unit_name
from .base import (
    AttributeRecord,
    AttributeValue,
    ConnectionRecord,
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
)

# Statements that belong to the node created or selected just before them
_NODE_STATEMENTS = ("setAttr", "addAttr", "rename", "lockNode")
_VALUE_TYPES = {"string": "STR", "stringArray": "STR#", "dataReferenceEdits": "REFE"}
# `setAttr -type` of values made of numbers alone, None for no type
_NUMBER_TYPES = (None, *COMPOUND_TAGS)
# Array types read as values. `.mb` does not decode `FLT#` yet, so neither does `.ma`
_ARRAY_SIZES = {k: v for k, v in ARRAY_SIZES.items() if k != "floatArray"}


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
            if len(before) != len(after):
                raise NotImplementedError("adding or removing reference edits in .ma")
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
        if value_type not in _ARRAY_SIZES:
            return None
        size = _ARRAY_SIZES[value_type]
        values = read_array(texts, size)
        return values if size == 1 else group_numbers(values, size)

    def mentions(self, text: str) -> bool:
        return self._document.contains(self._index, self._document.encode(text))


class MaNode(NodeRecord):
    """A `createNode` (or `select -ne`) statement and the statements after it."""

    def __init__(
        self, document: Document, index: int, end: int, storage: MaScene
    ) -> None:
        self._document = document
        self._index = index
        self._end = end
        self._storage = storage
        self._tokens_cache: list[Token] | None = None
        # setAttr statements added to the node, after its last one
        self._added: list[int] = []

    def _tokens(self) -> list[Token]:
        if self._tokens_cache is None:
            self._tokens_cache = self._document.tokens(self._index)
        return self._tokens_cache

    def _statements(self) -> list[int]:
        """Indices of the node's own statements, added ones included."""
        return list(range(self._index + 1, self._end)) + self._added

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

    def set_parent_name(self, value: str) -> None:
        self._replace_flag("-p", value)
        self._storage._parents = None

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
        for index in range(self._index + 1, self._end):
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
        return self.name in self._storage._parent_names()

    @property
    def is_transform(self) -> bool:
        return not self.is_default and "transform" in type_chain(self.type_name)

    def attributes(self) -> list[AttributeRecord]:
        return [
            MaAttribute(self._document, index)
            for index in self._statements()
            if self._document.command(index) == "setAttr"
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
            for position, number in enumerate(value):
                number_kind = kinds[position % len(kinds)] if kinds else None
                words.append(number_literal(number, boolean=number_kind == "bool"))
        text = document.newline + "\t" + " ".join(words) + ";"
        after = self._added[-1] if self._added else self._end - 1
        index = document.insert_after(after, text)
        self._added.append(index)
        return MaAttribute(document, index)

    def added_attributes(self) -> list[AddedAttribute]:
        document = self._document
        found = []
        for index in range(self._index + 1, self._end):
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
                )
            )
        return found


class MaReference(ReferenceRecord):
    """A `file -rdi` statement; depth 1 also has a `file -r` statement."""

    def __init__(self, document: Document, index: int, storage: MaScene) -> None:
        self._document = document
        self._index = index
        self._storage = storage

    def _value(self, flag: str) -> str | None:
        return _flag_text(self._document, self._document.tokens(self._index), flag)

    @property
    def path(self) -> str:
        return self._document.read(self._document.tokens(self._index)[-1].text)

    def set_path(self, value: str) -> None:
        indices = [self._index]
        if self.depth == 1:
            indices += [
                i
                for i in self._storage._top_references
                if _rfn(self._document, i) == self.node
            ]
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

    def set_plugs(self, source: str, destination: str) -> None:
        first, second = self._strings()
        self._document.replace_tokens(
            self._index,
            {
                first: _literal(self._document, source),
                second: _literal(self._document, destination),
            },
        )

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

    internal_units = False

    def __init__(self, data: bytes) -> None:
        document = self._document = Document(data)
        self.codepage = document.encoding
        self._nodes: list[NodeRecord] = []
        self._references: list[ReferenceRecord] = []
        self._top_references: list[int] = []
        self._connections: list[int] = []
        self._relationships: list[int] = []
        self._instances: list[int] = []
        self._file_info: list[int] = []
        self._requires: list[int] = []
        self._current_unit: int | None = None
        self._metadata: int | None = None
        self._parents: set[str] | None = None
        node_start = None
        for index in range(len(document)):
            command = document.command(index)
            if node_start is not None and command in _NODE_STATEMENTS:
                continue
            if node_start is not None:
                self._nodes.append(MaNode(document, node_start, index, self))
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
            elif command == "fileInfo":
                self._file_info.append(index)
            elif command == "requires":
                self._requires.append(index)
            elif command == "currentUnit":
                self._current_unit = index
            elif command == "applyMetadata":
                self._metadata = index
        if node_start is not None:
            self._nodes.append(MaNode(document, node_start, len(document), self))

    def _parent_names(self) -> set[str]:
        if self._parents is None:
            self._parents = set()
            for node in self._nodes:
                parent = node.parent_name
                if parent is not None:
                    self._parents.add(parent.rsplit("|", 1)[-1])
        return self._parents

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

    @property
    def file_info(self) -> dict[str, str]:
        info = {}
        for index in self._file_info:
            tokens = self._document.tokens(index)
            if len(tokens) < 3:
                raise ValueError("fileInfo with no value")
            info[self._document.read(tokens[1].text)] = self._document.read(
                tokens[2].text
            )
        return info

    @property
    def plugins(self) -> list[Plugin]:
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
        return plugins

    def nodes(self) -> list[NodeRecord]:
        return self._nodes

    def references(self) -> list[ReferenceRecord]:
        return self._references

    def connections(self) -> list[ConnectionRecord]:
        return [MaConnection(self._document, i) for i in self._connections]

    def relationships(self) -> list[RelationshipRecord]:
        return [MaRelationship(self._document, i) for i in self._relationships]

    def instances(self) -> list[InstanceRecord]:
        return [MaInstance(self._document, i) for i in self._instances]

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

    def check_text(self, text: str, path: bool) -> None:
        super().check_text(text, path)
        # Every string of a `.ma` is written in the code page
        try:
            self._document.encode(text)
        except UnicodeEncodeError:
            raise ValueError(
                f"{text!r} has characters code page {self.codepage} cannot hold"
            ) from None

    def replace_strings(self, replace: Callable[[str], str]) -> int:
        document = self._document
        replacer = Replacer(replace, self._nodes)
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
            if len(document.tokens(index)) < 3:
                raise ValueError("fileInfo with no value")
            swap(index, 1, replacer.text)
            swap(index, 2, replacer.text)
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
        for node in nodes:
            if not node.is_default:
                for flag in ("-n", "-p"):
                    position = _flag_value(node._tokens(), flag)
                    if position is not None:
                        swap(node._index, position, replacer.node)
            for index in node._statements():
                if document.command(index) != "setAttr":
                    continue
                if not any(document.contains(index, f'"{t}"') for t in _VALUE_TYPES):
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
        for index in self._connections:
            for position in MaConnection(document, index)._strings():
                swap(index, position, replacer.plug)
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
        return replacer.changed

    def to_bytes(self) -> bytes:
        return self._document.to_bytes()
