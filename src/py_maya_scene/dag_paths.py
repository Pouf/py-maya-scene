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


def parent_path(path: str) -> str:
    """The path of the parent, empty for a node of the world."""
    parent = path.rpartition("|")[0]
    return parent[:-2] if parent.endswith("->") else parent


def below(path: str, shape: bool) -> str:
    """`path` and the separator before its children, `->|` after a shape."""
    return path + ("->|" if shape else "|")


def names_path(name: str, path: str) -> bool:
    """Whether `name`, a short name, a partial path or a full path, names
    the node at `path`."""
    if name.startswith("|"):
        return path == name
    if "->" in name:
        return ends_with(path, name)
    return "|" not in name or path.endswith(f"|{name}")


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
