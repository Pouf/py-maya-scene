"""Which attributes of a node type hold file paths."""

from __future__ import annotations

from functools import lru_cache
from typing import Iterable

from ..data.file_attributes import EXTRA_FILE_ATTRIBUTES
from ..data.node_types import FILE_ATTRIBUTES, PARENT_TYPE_CHANGES, PARENT_TYPES


def maya_year(version: str) -> int:
    """The year a Maya version starts with, `2018` for `2018ff09`, and a
    year past every Maya for a version that names none."""
    return int(version[:4]) if version[:4].isdigit() else 9999


def changes_for(versions: Iterable[str], version: str) -> str | None:
    """Of the older Maya `versions` that tables of changes are kept for, the
    one a file saved by `version` goes by, the first at or after it."""
    year = maya_year(version)
    for older in sorted(versions):
        if year <= int(older):
            return older
    return None


@lru_cache(maxsize=None)
def type_chain(node_type: str, version: str = "") -> tuple[str, ...]:
    """`node_type` followed by its ancestors, nearest first, as the Maya
    `version` that saved a file has them, the newest when none is given."""
    older = changes_for(PARENT_TYPE_CHANGES, version)
    changes = {} if older is None else PARENT_TYPE_CHANGES[older]
    chain = []
    current: str | None = node_type
    while current:
        chain.append(current)
        current = changes.get(current) or PARENT_TYPES.get(current)
    return tuple(chain)


@lru_cache(maxsize=None)
def file_attribute_long_names() -> frozenset[str]:
    """Long names of every file path attribute, whatever the node type.

    Reference edits name attributes by long name, and the edited node's type
    is stored in the referenced file, not in the one holding the edits.
    """
    return frozenset(long for attrs in FILE_ATTRIBUTES.values() for _, long in attrs)


def file_attribute_short_name(node_type: str, long_name: str) -> str | None:
    """Short name of the file path attribute `long_name` of `node_type`."""
    for current in type_chain(node_type):
        for short, long in FILE_ATTRIBUTES.get(current, ()):
            if long == long_name:
                return short
    return None


@lru_cache(maxsize=None)
def file_attribute_names(node_type: str) -> frozenset[str]:
    """Short names of the file path attributes of `node_type`, inherited ones included."""
    names: set[str] = set()
    for current in type_chain(node_type):
        names.update(short for short, _ in FILE_ATTRIBUTES.get(current, ()))
        names.update(EXTRA_FILE_ATTRIBUTES.get(current, ()))
    return frozenset(names)
