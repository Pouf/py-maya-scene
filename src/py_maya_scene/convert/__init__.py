"""Conversion between `.mb` and `.ma`.

Each chunk of a `.mb` file has a `setAttr`-like statement in `.ma` and back,
in the same order. Values move between the formats' units through the
attribute schema. What the converter cannot place exactly is refused
(`ValueError`, or `NotImplementedError` for what it does not handle yet).
"""

from .to_ma import to_ma
from .to_mb import to_mb

__all__ = ["to_ma", "to_mb"]
