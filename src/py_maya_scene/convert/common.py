"""What both conversion directions share, attribute kinds, units and MEL
spellings of numbers."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Dict, Sequence

from ..attribute_paths import leaf_name, parse_path
from ..binary import scene_chunks as sc
from ..mel import float_literal, number_literal
from ..resolvers.attribute_specs import (
    FLOAT_KINDS,
    INT_KINDS,
    NUMBER_KINDS,
    added_attribute_specs,
    attribute_specs,
)
from ..resolvers.file_attributes import type_chain

if TYPE_CHECKING:
    from ..resolvers.attribute_specs import AttributeSpec

# Attribute specs of a node by short name
Specs = Dict[str, "AttributeSpec"]

# Value tag of a numeric compound > its `setAttr -type`
TAG_TYPES = {tag: name for name, tag in sc.COMPOUND_TAGS.items()}

# Numbers `.ma` writes per statement, like Maya, who splits longer ranges
NUMBERS_PER_STATEMENT = 500

# Statements of a mesh that `.mb` stores in its `MESH` chunk
MESH_ATTRIBUTES = frozenset(("vt", "ed", "n", "fc", "cd", "cvd", "pd", "hfd"))


def node_specs(node_type: str, version: str, added: list[sc.AddedAttribute]) -> Specs:
    """Specs of a node's attributes, its added ones included, by short name.
    Read only, since a node with no added attribute gets the cached specs."""
    if not added:
        return attribute_specs(node_type, version)
    specs = dict(attribute_specs(node_type, version))
    specs.update(added_attribute_specs(added))
    return specs


def is_mesh(node_type: str) -> bool:
    """Whether `node_type` is `mesh` or derives from it."""
    return "mesh" in type_chain(node_type)


def spec_of(specs: Specs, name: str) -> AttributeSpec | None:
    return specs.get(leaf_name(name))


def element_kinds(specs: Specs, name: str) -> list[str | None]:
    """Kinds of the numbers of one element of the attribute a record names,
    empty when the schema does not know it."""
    spec = spec_of(specs, name)
    if spec is None:
        return []
    if spec.kind in NUMBER_KINDS:
        return [spec.kind]
    if spec.kind == "other" and not spec.children:
        # Generic attributes hold a double in internal units in both formats
        return ["double"]
    kinds: list[str | None] = []
    for child in spec.children:
        child_spec = specs.get(child)
        kinds.append(child_spec.kind if child_spec is not None else None)
    return kinds


def typed_kinds(specs: Specs, name: str, value_type: str) -> list[str | None]:
    """Kinds of the numbers of a numeric compound (`-type "double3"`)."""
    kinds = element_kinds(specs, name)
    if value_type[-1].isdigit():
        size, kind = int(value_type[-1]), value_type[:-1]
    else:
        # reflectanceRGB and spectrumRGB
        size, kind = 3, "float"
    if len(kinds) == size:
        return kinds
    # No schema, the numbers of an added `-dt double3` hold no unit
    plain: list[str | None] = [kind] * size
    return plain


def is_sparse(specs: Specs, name: str) -> bool:
    """Whether a record holds sparse lists, a multi child with no index
    under a multi element or range (`wl[0:13].w`)."""
    if "]." not in name or name.endswith("]"):
        return False
    path = parse_path(name)
    if len(path) < 2 or path[-1][1] is not None or path[-2][1] is None:
        return False
    spec = specs.get(path[-1][0])
    return spec is not None and spec.multi


def literal(value: float, kind: str | None) -> str:
    """`value`, in the scene's units, as `.ma` writes a number of `kind`."""
    if kind == "bool":
        return number_literal(value, boolean=True)
    if kind in INT_KINDS:
        if not math.isfinite(value):
            raise ValueError(f"{value} for a whole number")
        return str(int(round(value)))
    if kind in FLOAT_KINDS:
        return float_literal(value)
    return number_literal(value)


def check_count(count: int, name: str, value_type: str, size: int, where: str) -> None:
    """Refuse a numeric compound value with other than `size` numbers per
    element of `name`."""
    elements = 1
    for _, index in parse_path(name):
        if index is not None:
            elements *= index[1] - index[0] + 1
    if count != elements * size:
        raise ValueError(f"{count} numbers for {elements} {value_type} in {where}")


def check_numbers(
    numbers: Sequence[float], kinds: Sequence[str | None], where: str
) -> None:
    """Refuse numbers whose kind is unknown, the unit to convert them with
    unknown too, unless they are 0."""
    if kinds:
        return
    for value in numbers:
        if value != 0:
            raise ValueError(f"no schema gives the kind of the numbers of {where}")
