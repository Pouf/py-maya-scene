"""Lossless statement list of a Maya ASCII (`.ma`) file.

A `.ma` file is a sequence of MEL statements ending with `;`. The document
keeps the text and each statement's end offset; a statement's text runs from
the previous end to its own, so it carries the whitespace and comments before
it. Edited statements are kept aside and spliced in on write, so everything
else is written back byte for byte.

The text is held as latin-1, one character per byte: MEL syntax is ASCII, the
string stays compact whatever the file's code page holds, and the bytes come
back exactly. `decode`/`encode` convert string values through the file's real
code page (its `//Codeset:`).
"""

from __future__ import annotations

import re
import sys
from array import array
from collections import OrderedDict
from copy import copy
from typing import Collection, Iterator, NamedTuple

from ..mel import unquote

# Possessive quantifiers (Python 3.11+) never backtrack; the patterns need no
# backtracking, so they match the same, 2.4 times faster on big groom files
_P = "+" if sys.version_info >= (3, 11) else ""
# A string literal, as an unrolled loop: runs of plain characters match at C
# speed and only escapes repeat (`(?:[^"\\]|\\.)*` repeats per character)
_STRING = rf'"[^"\\]*{_P}(?:\\.[^"\\]*{_P})*{_P}"'
# Leading whitespace and comment lines, the command word, then the arguments:
# runs of anything but quotes and `;`, and complete string literals
_STATEMENT = re.compile(
    rf'(?:\s|//[^\n]*\n)*{_P}([A-Za-z]\w*{_P})[^";]*{_P}(?:{_STRING}[^";]*{_P})*{_P};',
    re.S,
)
# Comment lines are skipped, the first statement carries the header comments
_TOKEN = re.compile(rf'{_STRING}|//[^\n]*|[^\s;"]+', re.S)
_CODESET = re.compile(r"//Codeset: (\S+)")
# Tokens kept, of the statements read last. A mesh statement holds millions
_TOKENS_CACHED = 65536
# What stands for a statement before the first one, to add statements after
_FIRST = -1


class _Token(NamedTuple):
    """A word or string literal of a statement, with its offsets in the statement."""

    text: str
    start: int
    end: int


def codeset_encoding(head: bytes) -> str:
    """Python encoding of a `.ma` file from its `//Codeset:` comment (code page 1252 if none)."""
    match = _CODESET.search(head.decode("latin-1"))
    codeset = match.group(1) if match else "1252"
    if codeset in ("65001", "UTF-8"):
        return "utf-8"
    encoding = f"cp{codeset}" if codeset.isdigit() else codeset
    # MEL syntax is ASCII, which the code page must keep as it is. A codec
    # unknown or not for text raises LookupError
    try:
        ascii_kept = "//".encode(encoding) == b"//"
    except LookupError:
        ascii_kept = False
    if not ascii_kept:
        raise ValueError(f"unknown code set {codeset!r}")
    return encoding


class Document:
    """The statements of a `.ma` file."""

    def __init__(self, data: bytes) -> None:
        self.encoding = codeset_encoding(data[:4096])
        self.text = data.decode("latin-1")
        # Offsets and command codes in arrays: big files hold ~10M statements
        self._ends = array("q")
        self._commands = array("H")
        self._command_names: list[str] = []
        codes: dict[str, int] = {}
        position = 0
        for match in _STATEMENT.finditer(self.text):
            if match.start() != position:
                raise ValueError(
                    f"unexpected text at offset {position}: {self.text[position : position + 60]!r}"
                )
            command = match.group(1)
            code = codes.get(command)
            if code is None:
                code = codes[command] = len(self._command_names)
                self._command_names.append(command)
            self._ends.append(match.end())
            self._commands.append(code)
            position = match.end()
        # After the last `;`: the `// End of` comment and final newline
        tail = self.text[position:]
        if tail.strip() and not all(
            line.startswith("//") for line in tail.split("\n") if line.strip()
        ):
            raise ValueError(f"unexpected text after the last statement: {tail[:60]!r}")
        self._edited: dict[int, str] = {}
        # Tokens of the statements read last, since plugs read a statement's
        # name, flags and values separately
        self._tokens_cache: OrderedDict[int, list[str]] = OrderedDict()
        self._tokens_cached = 0
        self.parsed = len(self._ends)
        """Number of statements read from the file. Added ones are numbered after."""
        # Statements added after a parsed one, numbered after the parsed ones
        self._inserted: dict[int, list[int]] = {}
        self._anchors: dict[int, int] = {}
        # The comments the document opens with, once a statement was added
        # between them and the first one
        self._header: str | None = None
        self.newline = "\r\n" if "\r\n" in self.text[:4096] else "\n"
        """Line end the file uses, for statements added to it."""

    def __len__(self) -> int:
        return len(self._ends)

    def command(self, index: int) -> str:
        """Command word of statement `index` (`createNode`, `setAttr`, ...)."""
        return self._command_names[self._commands[index]]

    def statement(self, index: int) -> str:
        """Text of statement `index`, with the whitespace and comments before it."""
        if index in self._edited:
            return self._edited[index]
        start = self._ends[index - 1] if index else 0
        return self.text[start : self._ends[index]]

    def contains(self, index: int, text: str) -> bool:
        """Whether statement `index` contains `text`, without copying it out."""
        if index in self._edited:
            return text in self._edited[index]
        start = self._ends[index - 1] if index else 0
        return self.text.find(text, start, self._ends[index]) != -1

    def tokens(self, index: int) -> list[str]:
        """Words and string literals of statement `index`, the command first.

        Maya splits long string literals into MEL concatenations, across
        lines and in reference edits within parentheses (`("part" + "part")`):
        such a run is one token, the joined literal.
        """
        cached = self._tokens_cache.get(index)
        if cached is not None:
            self._tokens_cache.move_to_end(index)
            return cached
        text = self.statement(index)
        tokens = _TOKEN.findall(text)
        if "+" in tokens or "(" in tokens:
            # There may be string literals to join
            tokens = [token.text for token in self._located(index)]
        elif "//" in text:
            tokens = [word for word in tokens if not word.startswith("//")]
        self._tokens_cache[index] = tokens
        self._tokens_cached += len(tokens)
        # The statement read last stays, however long
        while self._tokens_cached > _TOKENS_CACHED and len(self._tokens_cache) > 1:
            _, dropped = self._tokens_cache.popitem(last=False)
            self._tokens_cached -= len(dropped)
        return tokens

    def _located(self, index: int) -> list[_Token]:
        """The tokens of a statement with their offsets, which only an edit
        needs and which take several times longer to find. A run of joined
        literals spans all its parts."""
        text = self.statement(index)
        found = []
        for match in _TOKEN.finditer(text):
            word = match.group()
            if not word.startswith("//"):
                found.append(_Token(word, match.start(), match.end()))

        def is_string(position: int) -> bool:
            return position < len(found) and found[position][0].startswith('"')

        tokens = []
        position = 0
        while position < len(found):
            token, start, end = found[position]
            opened = token == "(" and is_string(position + 1)
            if opened or token.startswith('"'):
                position += opened
                parts = [found[position][0][1:-1]]
                end = found[position][2]
                while (
                    position + 2 < len(found)
                    and found[position + 1][0] == "+"
                    and is_string(position + 2)
                ):
                    parts.append(found[position + 2][0][1:-1])
                    end = found[position + 2][2]
                    position += 2
                if (
                    opened
                    and position + 1 < len(found)
                    and found[position + 1][0] == ")"
                ):
                    position += 1
                    end = found[position][2]
                token = '"' + "".join(parts) + '"'
            tokens.append(_Token(token, start, end))
            position += 1
        return tokens

    def replace_tokens(self, index: int, replacements: dict[int, str]) -> None:
        """Replace tokens of statement `index` (by token position) with new text."""
        text = self.statement(index)
        tokens = self._located(index)
        for position in sorted(replacements, reverse=True):
            token = tokens[position]
            text = text[: token.start] + replacements[position] + text[token.end :]
        self.replace(index, text)

    def replace_run(self, index: int, first: int, last: int, text: str) -> None:
        """Write `text` in place of the tokens `first` to `last` of a
        statement, -1 for its last one."""
        tokens = self._located(index)
        before = self.statement(index)
        after = before[: tokens[first].start] + text + before[tokens[last].end :]
        self.replace(index, after)

    def insert_after(self, index: int, text: str) -> int:
        """Add the statement `text`, with the whitespace before it, right after
        statement `index`, and return the new statement's index. Indices of
        other statements do not change."""
        match = _STATEMENT.fullmatch(text)
        if match is None:
            raise ValueError(f"not one statement: {text!r}")
        command = match.group(1)
        if command not in self._command_names:
            self._command_names.append(command)
        added = len(self._ends)
        self._ends.append(-1)  # in no slice of the parsed text
        self._commands.append(self._command_names.index(command))
        self._edited[added] = text
        anchor = self._anchors.get(index, index)
        followers = self._inserted.setdefault(anchor, [])
        if followers and followers[-1] == index:
            followers.append(added)
        else:
            # Right after a parsed statement comes before what was added after it
            position = followers.index(index) + 1 if index in followers else 0
            followers.insert(position, added)
        self._anchors[added] = anchor
        return added

    def place(self, index: int) -> int:
        """The index of the parsed statement an added one comes after, or that
        of a parsed statement itself."""
        return self._anchors.get(index, index)

    def insert_first(self, text: str) -> int:
        """Add the statement `text`, with the whitespace before it, before
        the first statement, after the comments the document opens with and
        what was added there before. Returns the new statement's index."""
        self._split_header()
        return self.append_after(_FIRST, text)

    def _split_header(self) -> None:
        """Hold the comments the document opens with apart from the first
        statement."""
        if self._header is None:
            first = self.statement(0)
            start = self._located(0)[0].start
            self._header = first[:start].rstrip()
            self.replace(0, self.newline + first[start:])

    def append_after(self, index: int, text: str) -> int:
        """Add the statement `text` after everything added after the parsed
        statement `index`, and return the new statement's index."""
        followers = self._inserted.get(index)
        return self.insert_after(followers[-1] if followers else index, text)

    def order(self, indices: Collection[int]) -> list[int]:
        """The statements `indices` in the order the file has them."""
        wanted = set(indices)
        found = []
        for anchor in sorted({self._anchors.get(index, index) for index in wanted}):
            if anchor in wanted:
                found.append(anchor)
            for added in self._inserted.get(anchor, ()):
                if added in wanted:
                    found.append(added)
        return found

    def remove_tokens(self, index: int, first: int, last: int) -> None:
        """Drop the tokens `first` to `last` of statement `index`, with the
        whitespace before them."""
        text = self.statement(index)
        tokens = self._located(index)
        text = text[: tokens[first - 1].end] + text[tokens[last].end :]
        self.replace(index, text)

    def replace(self, index: int, text: str) -> None:
        """Write `text` in place of statement `index`, which keeps its command."""
        self._edited[index] = text
        self._tokens_cached -= len(self._tokens_cache.pop(index, ()))

    def remove(self, index: int) -> None:
        """Drop statement `index`. Indices of other statements do not change,
        and its own names no command."""
        if index == 0:
            self._split_header()
        self._edited[index] = ""
        if "" not in self._command_names:
            self._command_names.append("")
        self._commands[index] = self._command_names.index("")
        self._tokens_cached -= len(self._tokens_cache.pop(index, ()))

    def decode(self, raw: str) -> str:
        """A string value as read from the document, in the file's code page."""
        if raw.isascii():
            return raw
        return raw.encode("latin-1").decode(self.encoding, "surrogateescape")

    def encode(self, text: str) -> str:
        """Text to write into the document, through the file's code page."""
        if text.isascii():
            return text
        return text.encode(self.encoding, "surrogateescape").decode("latin-1")

    def read(self, word: str) -> str:
        """The text of a string literal or bare word, in the file's code page."""
        return self.decode(unquote(word) if word.startswith('"') else word)

    def check_adoption(self, other: Document) -> None:
        """Refuse a file with text the code page of this one cannot hold."""
        if other.encoding == self.encoding:
            return
        for piece in other._pieces():
            try:
                self.encode(other.decode(piece))
            except UnicodeEncodeError as problem:
                text = problem.object[problem.start : problem.end]
                raise NotImplementedError(
                    f"text code page {self.encoding} cannot hold, {text!r}"
                ) from None

    def _pieces(self) -> Iterator[str]:
        # Unedited runs of statements as single slices
        start = 0
        edited = {i for i in self._edited if i < self.parsed}
        if self._header is not None:
            yield self._header
            for added in self._inserted.get(_FIRST, []):
                yield self._edited[added]
        for index in sorted(edited | set(self._inserted) - {_FIRST}):
            yield self.text[start : self._ends[index - 1] if index else 0]
            yield self.statement(index)
            for added in self._inserted.get(index, []):
                yield self._edited[added]
            start = self._ends[index]
        yield self.text[start:]

    def to_bytes(self) -> bytes:
        return "".join(self._pieces()).encode("latin-1")

    def edits(self) -> dict[int, str]:
        """The texts of the statements edited and added so far."""
        return dict(self._edited)

    def bytes_without(self, edits: dict[int, str]) -> bytes | None:
        """The bytes of the document with the edits made after `edits` and
        not these. None when one of these statements was edited again, or
        when one added since belongs to a node they add."""
        kept = copy(self)
        kept._edited = dict(self._edited)
        kept._inserted = {}
        for index, text in edits.items():
            if index == 0 or kept._edited.pop(index) != text:
                return None
        for anchor, followers in self._inserted.items():
            stay = []
            in_theirs = False
            for index in followers:
                starts_node = self.command(index) in ("createNode", "select")
                if index in edits:
                    in_theirs = in_theirs or starts_node
                    continue
                if not self._edited[index]:
                    # Added then removed
                    continue
                if starts_node:
                    in_theirs = False
                elif in_theirs:
                    return None
                stay.append(index)
            if stay:
                kept._inserted[anchor] = stay
        return kept.to_bytes()
