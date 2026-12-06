"""Payload layouts of the plugin data values conversion reads, Yeti's strand
data so far. Layouts are documented in `docs/file_format.md`."""

from __future__ import annotations

import struct
from typing import NamedTuple, Sequence

from .scene_chunks import Cursor, decode_text, encode_text

_U32 = struct.Struct("<I")
_KIND_FLAG = struct.Struct("<ii")
# Strand channel kind > numbers per item. Kind 0 holds whole numbers, 1 floats,
# 2 float triples
STRAND_WIDTHS = {0: 1, 1: 1, 2: 3}


class StrandChannel(NamedTuple):
    """A channel of strand data, its items' numbers in one flat list."""

    name: str
    kind: int
    flag: int
    values: Sequence[float]


class StrandData(NamedTuple):
    """`pgYetiMayaStrandData`, the strands of a Yeti groom: a format word, the
    groom's name, then its channels. Little-endian, unlike the chunks."""

    format: str
    name: str
    channels: list[StrandChannel]


def _text(cursor: Cursor) -> str:
    (size,) = _U32.unpack(cursor.take(4))
    return decode_text(cursor.take(size))


def _encode_text(text: str) -> bytes:
    raw = encode_text(text)
    return _U32.pack(len(raw)) + raw


def decode_strand_data(value: bytes) -> StrandData:
    cursor = Cursor(value)
    format_word = _text(cursor)
    name = _text(cursor)
    (count,) = _U32.unpack(cursor.take(4))
    channels = []
    for _ in range(count):
        channel = _text(cursor)
        kind, flag = _KIND_FLAG.unpack(cursor.take(8))
        if kind not in STRAND_WIDTHS:
            raise ValueError(f"strand channel {channel} of kind {kind}")
        (items,) = _U32.unpack(cursor.take(4))
        size = items * STRAND_WIDTHS[kind]
        code = "i" if kind == 0 else "f"
        values = list(struct.unpack(f"<{size}{code}", cursor.take(4 * size)))
        channels.append(StrandChannel(channel, kind, flag, values))
    if cursor.pos != len(value):
        raise ValueError("strand data with bytes left over")
    return StrandData(format_word, name, channels)


def encode_strand_data(data: StrandData) -> bytes:
    """`ValueError` for a number the channel cannot hold."""
    parts = [_encode_text(data.format), _encode_text(data.name)]
    parts.append(_U32.pack(len(data.channels)))
    for channel in data.channels:
        width = STRAND_WIDTHS.get(channel.kind)
        if width is None or len(channel.values) % width:
            raise ValueError(f"strand channel {channel.name} of kind {channel.kind}")
        parts.append(_encode_text(channel.name))
        code = "i" if channel.kind == 0 else "f"
        try:
            parts.append(_KIND_FLAG.pack(channel.kind, channel.flag))
            parts.append(_U32.pack(len(channel.values) // width))
            parts.append(struct.pack(f"<{len(channel.values)}{code}", *channel.values))
        except (struct.error, OverflowError) as error:
            raise ValueError(f"number out of range in {channel.name}") from error
    return b"".join(parts)
