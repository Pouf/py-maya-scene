"""DAG paths of nodes, `|grp|box`, with `->` before the nodes under a shape
as Maya writes them, `|plane|planeShape->|curve1`."""

from __future__ import annotations

import re

# Between the names of a path
SEPARATOR = r"(?:\||->\|?)"
_PARTS = re.compile(f"({SEPARATOR})")


def last_name(path: str) -> str:
    """The node's own name, the last of the path."""
    return path.replace("->", "|").rsplit("|", 1)[-1]


def path_parts(path: str) -> list[str]:
    """The names of the path and the separators between them, in turn, the
    names at even positions."""
    return _PARTS.split(path)


def ends_with(path: str, name: str) -> bool:
    """Whether `path` ends with the partial name `name`, level by level
    across `->`. Maya names a node under a shape by the shape, `->` then its
    own name there, leaving out the transform above a shape, as in
    `planeA->curve1Shape` or `a|planeShape->|curve1`."""
    levels = path.split("->|")
    parts = name.split("->")
    if len(levels) != len(parts):
        return False
    for level, part in zip(levels, parts):
        if not f"|{level.lstrip('|')}".endswith(f"|{part.lstrip('|')}"):
            return False
    return True
