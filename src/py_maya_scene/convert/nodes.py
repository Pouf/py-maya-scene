"""A scene, or one of its nodes to copy its records, in the other format."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..storage.ma import MaNode, MaScene
from ..storage.mb import MbNode, MbScene
from ..units import ANGLE_NAMES, LINEAR_NAMES
from .to_ma import node_statements, to_ma
from .to_mb import to_mb

if TYPE_CHECKING:
    from ..ascii.document import Document
    from ..storage.base import NodeRecord, SceneStorage
    from ..units import Units


def in_format(
    storage: SceneStorage, extension: str, units: Units | None = None, name: str = ""
) -> SceneStorage:
    """The scene of a storage in the format of an extension, itself when it
    has it. `units` are those of a `.ma`, `name` the file name its header
    gives."""
    if storage.extension == extension:
        return storage
    if isinstance(storage, MbScene):
        return MaScene(to_ma(storage, name, units))
    assert isinstance(storage, MaScene)  # the other format
    if storage._document.edits():
        # Read again, so that added and removed statements are in place
        storage = MaScene(storage.to_bytes())
    return MbScene(to_mb(storage))


def node_in_format(record: NodeRecord, main: SceneStorage) -> NodeRecord:
    """The record of a node, or its copy alone in a scene of the format and
    the units of `main` when that is another format."""
    if isinstance(main, MbScene) and isinstance(record, MaNode):
        document = record._document
        lines = [document.statement(record._index)]
        lines += [document.statement(index) for index in record._statements()]
        part = record._storage
        text = _header(part.version, part.units, _codeset(document)) + "\n".join(lines)
        alone = MaScene((text + "\n").encode("latin-1"))
        return MbScene(to_mb(alone)).nodes()[0]
    if isinstance(main, MaScene) and isinstance(record, MbNode):
        lines = node_statements(record, main.units)
        for line in lines:
            main.check_text(line, False)
        document = main._document
        text = _header(main.version, main.units, _codeset(document))
        text += "\n".join(lines) + "\n"
        return MaScene(text.encode(document.encoding)).nodes()[0]
    return record


def _codeset(document: Document) -> str:
    """The code page of a `.ma` as its header names it."""
    name = document.encoding
    return name[2:] if name.startswith("cp") else name


def _header(version: str, units: Units, codeset: str) -> str:
    linear, angle = LINEAR_NAMES[units.linear], ANGLE_NAMES[units.angle]
    return (
        f"//Maya ASCII {version} scene\n//Codeset: {codeset}\n"
        f'requires maya "{version}";\n'
        f"currentUnit -l {linear} -a {angle} -t {units.time};\n"
    )
