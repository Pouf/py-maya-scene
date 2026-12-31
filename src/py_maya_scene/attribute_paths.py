"""Attribute names as files write them, with element indices and ranges
(`uvst[0].uvsp[0:9]`)."""

from __future__ import annotations

import re
from typing import Container, Optional, Tuple

# Attribute name and index range of each level of an attribute path
Component = Tuple[str, Optional[Tuple[int, int]]]

# An attribute name with an optional index or index range, like `pt[0:9]`
_COMPONENT = re.compile(r"([^.\[\]]+)(?:\[([0-9]+)(?::([0-9]+))?\])?")
_PATH = re.compile(rf"{_COMPONENT.pattern}(?:\.{_COMPONENT.pattern})*")
_INDEX = re.compile(r"\[[^\]]*\]")


def leaf_name(attribute: str) -> str:
    """The attribute itself, without indices or parents (`uvst[0].uvsn` > `uvsn`)."""
    return _INDEX.sub("", attribute).split(".")[-1]


def root_name(attribute: str) -> str:
    """The first attribute of a path, without its index (`uvst[0].uvsn` > `uvst`)."""
    return attribute.partition("[")[0].partition(".")[0]


def parse_path(name: str) -> list[Component]:
    """`uvst[0].uvsp[0:9]` > `[("uvst", (0, 0)), ("uvsp", (0, 9))]`."""
    components: list[Component] = []
    for part in name.split("."):
        match = _COMPONENT.fullmatch(part)
        if match is None:
            raise ValueError(f"not an attribute path: {name!r}")
        attribute, first, last = match.groups()
        if first is None:
            components.append((attribute, None))
        else:
            components.append((attribute, (int(first), int(last or first))))
    return components


def check_path(name: str) -> None:
    """`ValueError` unless `name` is an attribute path."""
    if not _PATH.fullmatch(name):
        raise ValueError(f"{name!r} is not an attribute path")


def path_name(path: list[Component]) -> str:
    """The name files write for `path`, the multi elements that lead to the
    attribute then the attribute, compound parents left out (`uvst[0].uvsp[5]`)."""
    parts = []
    last = len(path) - 1
    for level, (name, index) in enumerate(path):
        if index is None:
            if level == last:
                parts.append(name)
        else:
            parts.append(name + index_text(index[0], index[1]))
    return ".".join(parts)


def renamed_path(path: str, names: Container[str], new: str) -> str:
    """`path` with each attribute on the way one of `names` called `new`."""
    parts = []
    for part in path.split("."):
        name = part.partition("[")[0]
        parts.append(new + part[len(name) :] if name in names else part)
    return ".".join(parts)


def index_text(first: int, last: int) -> str:
    """An element index (`[3]`) or range (`[0:7]`), as files write them."""
    return f"[{first}]" if first == last else f"[{first}:{last}]"


def element_width(count: int, index: tuple[int, int], size: int) -> int:
    """Numbers per element of a range record of `count` numbers, `size`
    unless they spread evenly over its elements otherwise. A colour set holds
    3 numbers per colour when RGB and 1 when alpha, where its spec has 4."""
    held = index[1] - index[0] + 1
    if count and count % held == 0:
        return count // held
    return size


def split_range(name: str) -> tuple[str, int | None, int]:
    """`uvst[0].uvsp[0:13]` > (`uvst[0].uvsp`, 0, 13), no index > (name, None, 0)."""
    if not name.endswith("]"):
        return name, None, 0
    base, _, index = name[:-1].rpartition("[")
    first, _, last = index.partition(":")
    return base, int(first), int(last or first)
