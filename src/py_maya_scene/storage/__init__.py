"""Format back-ends: the scene records of `.mb` and `.ma` files."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..binary import GROUP_TAGS
from .ma import MaScene
from .mb import MbScene

if TYPE_CHECKING:
    from .base import SceneStorage


def read_storage(data: bytes) -> SceneStorage:
    """The storage of a file, `.mb` or `.ma` by its content."""
    return MbScene(data) if data[:4] in GROUP_TAGS else MaScene(data)
