"""MEL string literals, as Maya writes them in `.ma` files and reference edits."""

from __future__ import annotations

import re
from functools import lru_cache

from .binary.scene_chunks import float32, float32_or_infinity

_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\t": "\\t", "\r": "\\r"}
_UNESCAPES = {v[1]: k for k, v in _ESCAPES.items()}
_ESCAPED = str.maketrans(_ESCAPES)
_LITERAL = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)"', re.S)
# A bare word as `.ma` files are read. `//` starts a comment, and a lone `(`,
# `+` or `)` joins the string literals around it
_BARE = r'(?!//|[(+)](?![^\s;"]))[^\s;"]+'
_BARE_WORD = re.compile(_BARE)
# Bare words and string literals, each after one space, as the reader joins them
_WORDS = re.compile(rf"(?: (?:{_LITERAL.pattern}|{_BARE}))*", re.S)


def quote(text: str) -> str:
    """`text` as a MEL string literal."""
    if "\x00" in text:
        raise ValueError(f"{text!r} holds a NUL character")
    return f'"{text.translate(_ESCAPED)}"'


def raw_literal(text: str) -> str:
    """`text` between quotes as it is, for text that holds its escapes
    already, as `fileInfo` keys and values do. A line end or a tab it
    holds raw is written escaped, as Maya stores them. `ValueError`
    when the text would not read back as one string."""
    for character in "\n\r\t":
        text = text.replace(character, _ESCAPES[character])
    literal = '"' + text + '"'
    if "\x00" in text or not _LITERAL.fullmatch(literal):
        raise ValueError(f"{text!r} does not read as one MEL string")
    return literal


def bare_word(text: str) -> str:
    """`text`, which must read back as one bare word, else `ValueError`."""
    if not _BARE_WORD.fullmatch(text):
        raise ValueError(f"{text!r} is not a MEL bare word")
    return text


def check_words(text: str) -> None:
    """`ValueError` unless `text` reads back as itself, bare words and
    string literals each after one space."""
    if not _WORDS.fullmatch(text):
        raise ValueError(f"{text!r} is not MEL words")


def unquote(literal: str) -> str:
    """The text of a MEL string literal (`"P:/a\\\\b"` > `P:/a\\b`)."""
    match = _LITERAL.fullmatch(literal)
    if match is None:
        raise ValueError(f"not a MEL string literal: {literal!r}")
    text = match.group(1)
    if "\\" not in text:
        return text
    return re.sub(
        r"\\(.)", lambda m: _UNESCAPES.get(m.group(1), m.group(1)), text, flags=re.S
    )


_STRING_SETATTR = re.compile(r' -type "string" ("[^"\\]*(?:\\.[^"\\]*)*")', re.S)


def string_setattr_value(arguments: str) -> str | None:
    """The value of `setAttr` arguments that set a string (` -type "string" "..."`), else None."""
    match = _STRING_SETATTR.fullmatch(arguments)
    return None if match is None else unquote(match.group(1))


def string_setattr_arguments(value: str) -> str:
    return f' -type "string" {quote(value)}'


# MEL's spellings of booleans, as `setAttr` writes them
_BOOLEANS = {"yes": 1.0, "on": 1.0, "true": 1.0, "no": 0.0, "off": 0.0, "false": 0.0}


def number(text: str) -> float:
    """A MEL number or boolean literal (`1`, `0.5`, `yes`, `off`); `ValueError` otherwise."""
    return _BOOLEANS[text] if text in _BOOLEANS else float(text)


def number_literal(value: float, boolean: bool = False) -> str:
    """`value` as a MEL literal, `yes` or `no` for a boolean, else the
    shortest text that reads back exactly, without a trailing `.0`."""
    if boolean:
        return "yes" if value else "no"
    text = repr(float(value))
    if text.endswith(".0"):
        text = text[:-2]
    return "0" if text == "-0" else text


@lru_cache(maxsize=65536)
def float_literal(value: float) -> str:
    """The shortest text that reads back as the same 32-bit float, `inf`
    beyond its range as Maya stores it. Scenes repeat their numbers, so the
    last texts are kept."""
    single = float32_or_infinity(value)
    for digits in range(6, 10):
        text = f"{single:.{digits}g}"
        if float32(float(text)) == single:
            break
    return "0" if text == "-0" else text
