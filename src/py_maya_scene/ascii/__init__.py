"""Text I/O layer for Maya ASCII (`.ma`) files."""

from .document import Document, codeset_encoding

__all__ = ["Document", "codeset_encoding"]
