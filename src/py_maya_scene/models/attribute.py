"""The value and flags of one attribute of a node, read across the records a
file stores for it, the way `getAttr` gives them."""

from __future__ import annotations

import math
from numbers import Real
from typing import TYPE_CHECKING, Any, Optional, Tuple

from ..attribute_paths import Component, element_width, leaf_name, parse_path, path_name
from ..binary.scene_chunks import (
    ARRAY_SIZES,
    DataValue,
    ReferenceEdits,
    Xform,
    float32,
    float32_or_infinity,
)
from ..resolvers.attribute_specs import FLOAT_KINDS, INT_KINDS, NUMBER_KINDS
from ..resolvers.file_attributes import file_attribute_names, type_chain
from ..storage.base import RecordFlags
from ..units import TICKS_PER_SECOND, round_half_away, scene_value
from .reference_values import edit_name

if TYPE_CHECKING:
    from typing import Iterable

    from ..resolvers.attribute_specs import AttributeSpec
    from ..storage.base import AttributeRecord, AttributeValue, ConnectionRecord
    from .node import Node

# Mesh vertices, edges, faces and normals, which `.mb` keeps in the mesh's
# `MESH` chunk where `.ma` writes `setAttr` statements
_MESH_DATA = frozenset(("vt", "ed", "fc", "n"))
# Data kinds whose values py_maya_scene decodes
_DATA_KINDS = frozenset(
    (
        "string stringArray matrix fltMatrix doubleArray floatArray Int32Array "
        "pointArray vectorArray componentList"
    ).split()
)

# Records whose value they decode themselves, strings, string arrays and
# reference edits
_RECORD_TYPES = ("STR", "STR#", "REFE")

# Whole numbers Maya keeps for each kind, times as ticks
_INT_RANGES = {
    "byte": (0, 255),
    "char": (-(2**7), 2**7 - 1),
    "short": (-(2**15), 2**15 - 1),
    "enum": (-(2**15), 2**15 - 1),
    "long": (-(2**31), 2**31 - 1),
    "int64": (-(2**63), 2**63 - 1),
    "time": (-(2**63), 2**63 - 1),
}
_FLOAT32_MAX = 3.4028234663852886e38

# Where a number of a value sits, by element index for a multi attribute
# and by child for a compound
Leaf = Tuple[int, ...]
# A record holding a number of the value, with the number's position in it,
# the number in the file's units and its kind
Source = Tuple["AttributeRecord", int, float, Optional[str]]


def full_path(
    components: list[Component], specs: dict[str, AttributeSpec]
) -> list[Component]:
    """`components` with the compound parents a stored name leaves out
    (`ovcr` > `do.ovrgb.ovcr`), so attributes and records compare level by level."""
    path: list[Component] = []
    for name, index in components:
        previous = path[-1][0] if path else None
        missing = []
        spec = specs.get(name)
        parent = spec.parent if spec is not None else None
        while parent is not None and parent != previous:
            missing.append((parent, None))
            parent_spec = specs.get(parent)
            parent = parent_spec.parent if parent_spec is not None else None
        path.extend(reversed(missing))
        path.append((name, index))
    return path


def in_first_order(
    attributes: Iterable[str], specs: dict[str, AttributeSpec]
) -> list[str]:
    """Plugs of a node in the order Maya lists them, given in that of their
    connections. The plugs of one attribute come together where the first of
    them came, a compound before its children and the elements of a multi by
    index."""
    # Where each attribute came among all, by the path that leads to it
    places: dict[tuple[Any, ...], int] = {}
    ranks: dict[str, list[tuple[int, tuple[int, int]]]] = {}
    for attribute in dict.fromkeys(attributes):
        path = full_path(parse_path(attribute), specs)
        rank = []
        for level, (name, index) in enumerate(path):
            place = places.setdefault((*path[:level], name), len(places))
            rank.append((place, index or (-1, -1)))
        ranks[attribute] = rank
    return sorted(ranks, key=ranks.__getitem__)


def _contains(outer: tuple[int, int] | None, inner: tuple[int, int] | None) -> bool:
    if outer is None or inner is None:
        return outer is None and inner is None
    return outer[0] <= inner[0] and inner[1] <= outer[1]


def _same_plug(
    index: tuple[int, int] | None, record_index: tuple[int, int] | None
) -> bool:
    """Whether a record's flags are those of the plug at `index`. A range
    record's flags, lock included, are the multi's. An element's come from
    records of that element only."""
    if index is not None:
        return record_index == index
    return record_index is None or record_index[0] != record_index[1]


def _overlap(path: list[Component], other: list[Component]) -> bool:
    """Whether one path is the other, a parent of it, or shares elements with it."""
    for level in range(min(len(path), len(other))):
        name, index = path[level]
        other_name, other_index = other[level]
        if name != other_name:
            return False
        if index is not None and other_index is not None:
            if index[1] < other_index[0] or other_index[1] < index[0]:
                return False
    return True


def _prefix_matches(path: list[Component], record: list[Component], count: int) -> bool:
    """Whether the first `count` levels of `record` hold those of `path`."""
    for level in range(count):
        name, index = path[level]
        record_name, record_index = record[level]
        if name != record_name or not _contains(record_index, index):
            return False
    return True


def attribute_path(
    record: list[Component], specs: dict[str, AttributeSpec]
) -> list[Component]:
    """The attribute a record holds a part of, its numeric compound parent
    for a child stored apart and its multi for elements."""
    path = record
    while len(path) > 1 and path[-1][1] is None:
        parent = specs.get(path[-2][0])
        if parent is None or not _number_compound(parent, specs):
            break
        path = path[:-1]
    if path[-1][1] is not None:
        path = path[:-1] + [(path[-1][0], None)]
    return path


def _number_compound(spec: AttributeSpec, specs: dict[str, AttributeSpec]) -> bool:
    if not spec.children:
        return False
    for child in spec.children:
        child_spec = specs.get(child)
        if child_spec is None or child_spec.kind not in NUMBER_KINDS:
            return False
    return True


def _within_limits(spec: AttributeSpec, number: float) -> bool:
    """Whether `number`, in internal units, is within the attribute's hard
    limits and enum fields. Maya holds no time to its limits."""
    if spec.kind == "time":
        return True
    if spec.kind in INT_KINDS or spec.kind == "bool":
        number = round(number)
    if spec.minimum is not None and number < spec.minimum:
        return False
    if spec.maximum is not None and number > spec.maximum:
        return False
    return spec.fields is None or number in spec.fields


def _flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"flags take True or False, not {value!r}")
    return value


def _record_type(value: Any) -> str:
    """The type of the records that store `value`."""
    if isinstance(value, str):
        return "STR"
    if isinstance(value, ReferenceEdits):
        return "REFE"
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return "STR#"
    raise TypeError(f"not a string, a list of str or reference edits: {value!r}")


class Attribute:
    """One attribute of a node, or one element of a multi attribute, with the
    value and flags the file gives it, like `getAttr`.

    Values are in the scene's units (`Scene.units`). One number is a bool,
    int or float, a numeric compound a tuple, the elements of a multi
    attribute and an array a list, and an `xform` matrix an `Xform`. String
    arrays are lists of str and reference edits `ReferenceEdits`. The file
    stores static values, so an attribute driven by a connection or an
    animation curve gives its stored value, not the evaluated one.
    """

    def __init__(self, node: Node, name: str) -> None:
        self.node = node
        self.name = name
        """Name with short attribute names (`uvst[0].uvsp[3]`)."""
        specs = node._specs()
        self._path = full_path(parse_path(name), specs)
        self._spec = specs.get(self._path[-1][0])

    def __repr__(self) -> str:
        return f"Attribute({self.node.name}.{self.name})"

    @property
    def spec(self) -> AttributeSpec | None:
        """What the schema or the node's added attributes say of the attribute."""
        return self._spec

    def _is_array(self) -> bool:
        return self._spec is not None and self._spec.multi and self._path[-1][1] is None

    def _records(self) -> list[tuple[AttributeRecord, list[Component]]]:
        return self.node._record_paths(self._path[0][0])

    # Values

    def _kinds(self, attribute: str) -> list[str | None]:
        """Kinds of the numbers of one element of `attribute`."""
        spec = self.node._specs().get(attribute)
        if spec is None:
            return []
        if spec.kind in NUMBER_KINDS:
            return [spec.kind]
        kinds: list[str | None] = []
        for child in spec.children:
            child_spec = self.node._specs().get(child)
            kinds.append(child_spec.kind if child_spec is not None else None)
        return kinds

    def _number_leaves(self) -> dict[Leaf, list[Source]]:
        """Each number of the value, in the file's units, with every record
        that holds it in file order. The last one gives the value."""
        path = self._path
        depth = len(path)
        array = self._is_array()
        assert self._spec is not None  # value() handles attributes with no spec
        children = self._spec.children
        leaves: dict[Leaf, list[Source]] = {}
        for record, record_path in self._records():
            levels = len(record_path)
            kinds = self._kinds(record_path[-1][0])
            if levels == depth and record_path[-1][0] == path[-1][0]:
                # The attribute itself, a range holding it, or elements of a multi
                if not _prefix_matches(path, record_path, depth - 1):
                    continue
                index = path[-1][1]
                record_index = record_path[-1][1]
                if array:
                    if record_index is None:
                        continue
                    elements = list(range(record_index[0], record_index[1] + 1))
                elif _contains(record_index, index):
                    elements = [index[0] if index is not None else 0]
                else:
                    continue
                numbers = record.numbers(kinds)
                if numbers is None:
                    continue
                size = max(len(kinds), 1)
                if record_index is not None and size > 1:
                    width = element_width(len(numbers[0]), record_index, size)
                    if width != size:
                        raise NotImplementedError(
                            f"{self} holds {width} numbers per element, not {size}"
                        )
                first = record_index[0] if record_index is not None else 0
                for element in elements:
                    start = (element - first) * size
                    for child in range(size):
                        if start + child >= len(numbers[0]):
                            break
                        key: Leaf = (element,) if array else ()
                        if len(kinds) > 1:
                            key = key + (child,)
                        at = start + child
                        source = (record, at, numbers[0][at], numbers[1][at])
                        leaves.setdefault(key, []).append(source)
            elif levels == depth - 1 and not array:
                # A compound element holding the attribute as one of its children
                parent_name = record_path[-1][0]
                parent_spec = self.node._specs().get(parent_name)
                if (
                    parent_spec is None
                    or path[-1][0] not in parent_spec.children
                    or not _prefix_matches(path, record_path, levels)
                ):
                    continue
                numbers = record.numbers(kinds)
                if numbers is None:
                    continue
                index = path[-2][1]
                record_index = record_path[-1][1]
                first = record_index[0] if record_index is not None else 0
                element = index[0] if index is not None else 0
                at = (element - first) * len(kinds) + parent_spec.children.index(
                    path[-1][0]
                )
                if at < len(numbers[0]):
                    source = (record, at, numbers[0][at], numbers[1][at])
                    leaves.setdefault((), []).append(source)
            elif levels == depth + 1 and record_path[-1][0] in children:
                # A child of the attribute, or of one element of a multi
                if record_path[-1][1] is not None:
                    continue
                child = children.index(record_path[-1][0])
                if array:
                    if not _prefix_matches(path, record_path, depth - 1):
                        continue
                    element_index = record_path[-2][1]
                    if (
                        record_path[-2][0] != path[-1][0]
                        or element_index is None
                        or element_index[0] != element_index[1]
                    ):
                        continue
                    key = (element_index[0], child)
                elif _prefix_matches(path, record_path, depth):
                    key = (child,)
                else:
                    continue
                numbers = record.numbers(self._kinds(record_path[-1][0]))
                if numbers is not None and numbers[0]:
                    source = (record, 0, numbers[0][0], numbers[1][0])
                    leaves.setdefault(key, []).append(source)
        return leaves

    def _convert(self, number: float, kind: str | None, internal: bool) -> Any:
        """A number in the scene's units, typed like `getAttr` gives it."""
        if kind is None:
            return number
        size = self.node.scene.units.size(kind)
        if size != 1:
            # Maya holds the number in internal units and gives it back from there
            number = number if internal else number * size
            if kind in FLOAT_KINDS:
                return scene_value(float32_or_infinity(number), kind, size)
            number = scene_value(number, kind, size)
        if kind == "bool":
            # A number rounds to a whole one first, a half away from zero
            return abs(number) >= 0.5
        if kind in INT_KINDS:
            if not math.isfinite(number):
                raise ValueError(f"{self} holds {number}, not a whole number")
            return round_half_away(number)
        if kind in FLOAT_KINDS:
            return float32_or_infinity(number)
        return float(number)

    def _default(self, attribute: str) -> Any:
        """The default of one element of `attribute`, typed and in scene units."""
        specs = self.node._specs()
        spec = specs[attribute]
        if spec.kind in NUMBER_KINDS:
            default = spec.default if spec.default is not None else 0.0
            if spec.kind == "time":
                default = default * TICKS_PER_SECOND
            return self._convert(float(default), spec.kind, True)
        values = []
        for position, child in enumerate(spec.children):
            child_spec = specs.get(child)
            if child_spec is not None and child_spec.kind in NUMBER_KINDS:
                values.append(self._default(child))
            elif isinstance(spec.default, list) and position < len(spec.default):
                values.append(float(spec.default[position]))
            else:
                values.append(0.0)
        return tuple(values)

    def _data_value(self) -> Any:
        """A string, array or matrix value, or the elements of a multi of them."""
        array = self._is_array()
        depth = len(self._path)
        found: dict[int, Any] = {}
        for record, record_path in self._records():
            if len(record_path) != depth or record_path[-1][0] != self._path[-1][0]:
                continue
            if not _prefix_matches(self._path, record_path, depth - 1):
                continue
            index = record_path[-1][1]
            if array:
                if index is None or index[0] != index[1]:
                    continue
                key = index[0]
            elif _contains(index, self._path[-1][1]):
                key = 0
            else:
                continue
            if record.type in ("STR", "STR#"):
                value: Any = record.get_value()
            elif self._spec is not None and self._spec.kind == "componentList":
                value = record.components()
            else:
                value = record.data()
            if value is not None:
                found[key] = value
        if array:
            return [self._typed_data(found[i]) for i in sorted(found)]
        if not found:
            # None for an attribute with no default data, as `getAttr` gives
            default = self._spec.default if self._spec is not None else None
            return list(default) if isinstance(default, list) else default
        return self._typed_data(found[0])

    def _typed_data(self, value: Any) -> Any:
        if self._spec is not None and self._spec.kind == "Int32Array":
            integers = []
            for v in value:
                if not math.isfinite(v):
                    raise ValueError(f"{self} holds {v}, not an integer")
                integers.append(int(v))
            return integers
        return value

    @property
    def value(self) -> Any:
        """The value, in the scene's units. `NotImplementedError` for kinds
        of value not decoded yet (meshes, curves...), and for attributes
        that are not stored (outputs)."""
        spec = self._spec
        if spec is not None and not spec.storable:
            raise NotImplementedError(f"{self} is not stored, Maya computes it")
        changes = self.node._changes
        if changes is not None and changes.unread and edit_name(self) in changes.unread:
            raise NotImplementedError(f"{self} has a value of a reference edit")
        if self._path[0][0] in _MESH_DATA and "mesh" in type_chain(self.node.type):
            raise NotImplementedError(f"{self} is mesh data, not decoded yet")
        if spec is not None and spec.kind in _DATA_KINDS:
            return self._data_value()
        if not self._is_numeric():
            # Strings of attributes no spec describes, reference edits
            records = [r for r in self._exact_records() if r.type in _RECORD_TYPES]
            if records:
                return records[-1].get_value()
            if spec is not None:
                raise NotImplementedError(f"{spec.kind} values are not decoded yet")
        internal = self.node._record.internal_units
        if spec is None:
            return self._stored_numbers(internal)
        if len(self._path) == 2 and self._path[1][1] is not None:
            sparse = Attribute(
                self.node, path_name(self._path[:1] + [(self._path[1][0], None)])
            )._sparse()
            if sparse is not None:
                if spec.kind not in ("double", "float"):
                    raise NotImplementedError(
                        f"{self} is in sparse lists of {spec.kind}"
                    )
                return sparse.get(self._path[1][1][0], self._default(spec.short_name))
        leaves = self._number_leaves()
        if not leaves and self._in_internal_multi():
            raise NotImplementedError(f"{self} is kept by the node, not stored")
        if self._is_array():
            return list(self._elements(spec, leaves).values())
        return self._element_value(spec, leaves, (), internal)

    @value.setter
    def value(self, value: Any) -> None:
        """Store a value given in the scene's units, in every record that
        holds the attribute. Refused, as Maya refuses it, for a locked or
        connected attribute, a multi with no element index, and a number
        out of the attribute's range. An attribute the file does not store
        gets a record of its own."""
        if self.locked:
            raise ValueError(f"{self} is locked")
        if self._is_connected():
            raise ValueError(f"{self} is connected")
        self._write(value)

    def _is_numeric(self) -> bool:
        spec = self._spec
        if spec is None:
            return False
        return spec.kind in NUMBER_KINDS or _number_compound(spec, self.node._specs())

    def _is_range(self) -> bool:
        for _, index in self._path:
            if index is not None and index[0] != index[1]:
                return True
        return False

    def _unindexed_multi(self, levels: int) -> bool:
        """Whether one of the first `levels` levels of the path is a multi
        with no element index."""
        specs = self.node._specs()
        for name, index in self._path[:levels]:
            spec = specs.get(name)
            if spec is not None and spec.multi and index is None:
                return True
        return False

    def _in_internal_multi(self) -> bool:
        """Whether the attribute is, or is in, a multi whose elements the node keeps:
        the file leaves those out (mesh vertices, animation key tangents).
        It has the weights of a deformer, a missing one is the default."""
        if self._path[0][0] == "wl":
            return False
        specs = self.node._specs()
        for name, _ in self._path:
            spec = specs.get(name)
            if spec is not None and spec.multi and spec.internal:
                return True
        return False

    def _sparse(self) -> dict[int, float] | None:
        """The elements of the child multi of one element of a multi that a
        record of sparse lists holds (`wl[0:99].w`), index and number in the
        file's units, None when no such record covers the element."""
        path = self._path
        if len(path) != 2 or path[0][1] is None or path[1][1] is not None:
            return None
        index = path[0][1][0]
        found = None
        for record, record_path in self._records():
            if len(record_path) != 2 or record_path[1] != (path[1][0], None):
                continue
            covered = record_path[0][1]
            if covered is None or not covered[0] <= index <= covered[1]:
                continue
            lists = self._sparse_lists(record)
            if lists is None:
                continue
            if len(lists) != covered[1] - covered[0] + 1:
                # A record of the sizes of the multis, no sparse lists
                continue
            found = {n: self._held(v) for n, v in lists[index - covered[0]]}
        return found

    def _held(self, number: float) -> float:
        """A number of sparse lists as Maya holds it, which a `.ma` may write
        with fewer digits."""
        single = self._spec is not None and self._spec.kind == "float"
        return float32(number) if single else number

    def _sparse_lists(
        self, record: AttributeRecord
    ) -> list[list[tuple[int, float]]] | None:
        """The sparse lists of a record, None for a record that holds none."""
        # Decoded once, a loop over the elements reads the record each time
        cache = self.node._sparse_cache
        if id(record) not in cache:
            try:
                cache[id(record)] = record.sparse()
            except (NotImplementedError, ValueError):
                cache[id(record)] = None
        return cache[id(record)]

    def _sparse_elements(self) -> dict[int, dict[int, float]] | None:
        """For a multi whose one child is a multi of numbers, as `wl` and its
        `w`, the child elements of each element the file stores, as
        `wl[n].w[m]` gives them, read in one pass over the records. None when
        a record stores some outside sparse lists."""
        spec = self._spec
        if spec is None or len(self._path) != 1 or len(spec.children) != 1:
            return None
        name = spec.children[0]
        child = self.node._specs().get(name)
        if child is None or not child.storable:
            return None
        if child.kind not in ("double", "float"):
            return None
        found: dict[int, dict[int, float]] = {}
        for record, path in self._records():
            if path[1:] not in ([], [(name, None)]):
                return None
            covered = path[0][1]
            if covered is None:
                continue
            elements = range(covered[0], covered[1] + 1)
            for index in elements:
                found.setdefault(index, {})
            lists = self._sparse_lists(record) if len(path) == 2 else None
            if lists is None or len(lists) != len(elements):
                continue
            for index, pairs in zip(elements, lists):
                found[index].update(pairs)
        numbers = {}
        for index in sorted(found):
            held = sorted(found[index].items())
            rounded = float32 if child.kind == "float" else float
            numbers[index] = {place: rounded(number) for place, number in held}
        return numbers

    def _element_indices(self) -> list[int]:
        """The elements of a multi named with no index that the file stores
        a value of, or of an attribute under them."""
        depth = len(self._path)
        found: set[int] = set(self._sparse() or ())
        for _, record_path in self._records():
            if len(record_path) < depth:
                continue
            if not _prefix_matches(self._path, record_path, depth - 1):
                continue
            name, index = record_path[depth - 1]
            if name == self._path[-1][0] and index is not None:
                found.update(range(index[0], index[1] + 1))
        return sorted(found)

    def _stored_numbers(self, internal: bool) -> Any:
        """The numbers of the last record named like the attribute, as stored, for
        an attribute no spec describes. `.mb` times are found by their bits."""
        found = None
        for record, record_path in self._records():
            if record_path == self._path:
                numbers = record.numbers(())
                if numbers is not None and numbers[0]:
                    found = numbers
        if found is None:
            raise KeyError(f"{self.node.name} stores no value for {self.name!r}")
        values = []
        for number, kind in zip(*found):
            values.append(self._convert(number, kind, internal))
        return values[0] if len(values) == 1 else values

    def _elements(
        self, spec: AttributeSpec, leaves: dict[Leaf, list[Source]]
    ) -> dict[int, Any]:
        internal = self.node._record.internal_units
        found = {}
        for index in sorted({key[0] for key in leaves}):
            found[index] = self._element_value(spec, leaves, (index,), internal)
        return found

    def _element_values(self) -> dict[int, Any]:
        """The elements of a multi of numbers the file stores, by index, in
        the scene's units, each record read once."""
        assert self._spec is not None and self._is_array()
        found = self._elements(self._spec, self._number_leaves())
        sparse = None
        if self._spec.kind in ("double", "float"):
            sparse = self._sparse()
        for index in self._element_indices():
            if index in found:
                continue
            if sparse is not None:
                found[index] = sparse.get(index, self._default(self._spec.short_name))
            else:
                # One number of the element, in a record of several elements
                found[index] = Attribute(self.node, f"{self.name}[{index}]").value
        return found

    def _element_value(
        self,
        spec: AttributeSpec,
        leaves: dict[Leaf, list[Source]],
        key: Leaf,
        internal: bool,
    ) -> Any:
        if spec.kind in NUMBER_KINDS:
            if key not in leaves:
                return self._default(spec.short_name)
            return self._convert(leaves[key][-1][2], spec.kind, internal)
        values = []
        defaults = self._default(spec.short_name)
        for child in range(len(spec.children)):
            sources = leaves.get(key + (child,))
            if sources is None:
                values.append(defaults[child])
            else:
                child_spec = self.node._specs()[spec.children[child]]
                values.append(self._convert(sources[-1][2], child_spec.kind, internal))
        return tuple(values)

    def _write(self, value: Any, kept: bool = False, bounded: bool = True) -> None:
        """Store a value with no lock or connection check, as a plug keeps
        the value its source gave once disconnected. `kept` is for an
        element of a multi the node keeps that files store all the same, the
        ids of a layer manager. Not `bounded` takes a number out of the
        attribute's limits, as commands with checks of their own do."""
        spec = self._spec
        if spec is not None and not spec.storable:
            raise ValueError(f"{self} is not stored, Maya computes it")
        if self._unindexed_multi(len(self._path)):
            raise ValueError(f"{self} needs an element index")
        if self._is_range():
            raise NotImplementedError(f"{self} is a range of elements")
        if len(self._path) == 2 and self._path[1][1] is not None:
            parent = self._path[:1] + [(self._path[1][0], None)]
            if Attribute(self.node, path_name(parent))._sparse() is not None:
                raise NotImplementedError(f"{self} is in sparse lists")
        if spec is None or not self._is_numeric():
            self._set_data(value)
            return
        numbers: dict[Leaf, Any]
        if spec.kind in NUMBER_KINDS:
            numbers = {(): value}
        else:
            if len(value) != len(spec.children):
                raise ValueError(f"{self} takes {len(spec.children)} values")
            numbers = {(child,): v for child, v in enumerate(value)}
        leaves = self._number_leaves()
        if self._in_internal_multi() and not leaves and not kept:
            raise NotImplementedError(f"{self} is kept by the node, not stored")
        # Every number is checked before the first write, the limits only for
        # those that change
        internal = self.node._record.internal_units
        if spec.kind in NUMBER_KINDS:
            number_specs = [spec]
        else:
            number_specs = [self.node._specs().get(c) for c in spec.children]
        try:
            read = self.value
        except ValueError:
            # A number the file holds damaged is written over
            read = None
        except NotImplementedError:
            if not kept:
                raise
            read = None
        reads = list(read) if isinstance(read, tuple) else [read] * len(numbers)
        files: dict[Leaf, float] = {}
        changed = []
        for position, key in enumerate(sorted(numbers)):
            change = numbers[key] != reads[position]
            files[key] = self._to_file(
                numbers[key], number_specs[position], internal, change and bounded
            )
            if change:
                changed.append(key)
        self.node._touch(self)
        if not changed and (leaves or self._path[-1][1] is None):
            # Writing back the value read keeps the stored bytes, but a new
            # element of a multi is made, as in Maya
            return
        if not changed:
            changed = list(numbers)
        self.node.scene._before_edit()
        if spec.kind == "compound" and self._path[-1][1] is None:
            # Maya stores a compound that is not a multi element child by
            # child, and ignores a record of the whole compound
            for key in changed:
                if key in leaves:
                    for record, position, _, kind in leaves[key]:
                        record.set_number(position, kind, files[key])
                else:
                    child = self._path + [(spec.children[key[0]], None)]
                    Attribute(self.node, path_name(child))._add_record([files[key]])
            return
        if any(key not in leaves for key in numbers):
            # A record of its own for the attribute, which later records override
            flags = self._current_flags()
            if flags.locked:
                # Maya reads no value after the record that locks the plug,
                # so the value goes in a record that takes its flags
                kinds = self._kinds(spec.short_name)
                for record in self._exact_records():
                    if record.numbers(kinds) is None:
                        self.node._record.remove_records([record])
                self.node._forget_records()
            self._add_record_with([files[key] for key in sorted(numbers)], flags)
            return
        for key in changed:
            for record, position, _, kind in leaves[key]:
                record.set_number(position, kind, files[key])

    def _write_range(self, values: list[Any]) -> None:
        """Store the elements of a range in one record. `values` holds a
        number or a tuple of numbers in the scene's units for each. With no
        lock or connection check."""
        spec = self._spec
        first, last = self._path[-1][1] or (0, 0)
        if spec is None or not self._is_numeric() or last - first + 1 != len(values):
            raise NotImplementedError(f"{self} is a range of elements")
        for _, index in self._path[:-1]:
            if index is not None and index[0] != index[1]:
                raise NotImplementedError(f"{self} is a range of elements")
        numbers = self._range_numbers(values)
        name = path_name([*self._path[:-1], (self._path[-1][0], None)])
        for index in range(first, last + 1):
            self.node._touch(Attribute(self.node, f"{name}[{index}]"))
        self.node.scene._before_edit()
        flags = RecordFlags(False, spec.keyable, spec.channel_box)
        self._add_record_with(numbers, flags)

    def _range_numbers(self, values: list[Any]) -> list[float]:
        """The numbers of elements of the multi as its file stores them."""
        spec = self._spec
        assert spec is not None  # checked by the caller
        node = self.node
        if spec.kind in NUMBER_KINDS:
            number_specs = [spec]
        else:
            number_specs = [node._specs().get(child) for child in spec.children]
        internal = node._record.internal_units
        numbers = []
        for value in values:
            items = value if isinstance(value, tuple) else (value,)
            for item, item_spec in zip(items, number_specs):
                # A number the file cannot hold is refused with nothing changed
                numbers.append(self._to_file(item, item_spec, internal, False))
        return numbers

    def _replace_elements(self, values: list[Any]) -> None:
        """Store every element of a multi of numbers as one record of them
        all, as Maya writes them, in place of the records that held it.
        `values` are numbers or tuples of numbers in the scene's units, one
        per element from index 0. With no lock or connection check."""
        spec = self._spec
        if spec is None or not spec.multi or self._path[-1][1] is not None:
            raise ValueError(f"{self} is no multi of the node")
        node = self.node
        numbers = self._range_numbers(values)
        node._own()
        node.scene._before_edit()
        depth = len(self._path)
        records = []
        for record, path in self._records():
            # Only the records of this multi, not those of its neighbours
            if path[: depth - 1] == self._path[:-1] and len(path) >= depth:
                if path[depth - 1][0] == self._path[-1][0]:
                    records.append(record)
        node._record.remove_records(records)
        node._record.add_size(self.name, len(values))
        node._forget_records()
        if not values:
            return
        whole = Attribute(node, f"{self.name}[0:{len(values) - 1}]")
        whole._add_record_with(
            numbers, RecordFlags(False, spec.keyable, spec.channel_box)
        )

    def _store_data(
        self, value: DataValue | list[Any], value_type: str = "matrix"
    ) -> None:
        """Store a typed value, a matrix or an `xform` by default, in a
        record of its own, in place of the records of the plug. With no lock
        or connection check."""
        node = self.node
        node._touch(self)
        node.scene._before_edit()
        records = [record for record, path in self._records() if path == self._path]
        # A value the file cannot hold is refused with the old one kept
        added = node._record.add_typed(path_name(self._path), value_type, value)
        node._record.remove_records(records)
        node._swap_records(records, added, self._path)

    def _remove_element_records(self) -> None:
        """Remove the records of an element of a multi and of what is under
        it, the size of the multi left as it is, as Maya leaves it for UV
        sets. With no lock or connection check."""
        path = self._path
        node = self.node
        node._own()
        node.scene._before_edit()
        for record, record_path in list(self._records()):
            if record_path[: len(path)] == path:
                node._record.remove_records([record])
            elif (
                len(record_path) >= len(path)
                and record_path[: len(path) - 1] == path[:-1]
            ):
                level = record_path[len(path) - 1]
                index = path[-1][1]
                if (
                    level[0] == path[-1][0]
                    and level[1] is not None
                    and index is not None
                ):
                    low, high = level[1]
                    if low <= index[0] <= high and low != high:
                        raise NotImplementedError(
                            f"removing {self} from a record of a range"
                        )
        node._forget_records()

    def _remove_element(self) -> None:
        """Remove an element of a multi, the records that hold it and what
        is under it, and give the multi its new size. With no lock or
        connection check."""
        path = self._path
        depth = len(path) - 1
        covered = path[-1][1]
        if covered is None or covered[0] != covered[1]:
            raise ValueError(f"{self} is no element of a multi")
        index = covered[0]
        node = self.node
        parent = path[:-1] + [(path[-1][0], None)]
        if depth == 0 and self._spec is not None and len(self._spec.children) == 1:
            child = node._specs().get(self._spec.children[0])
            if child is not None and child.multi and not child.children:
                self._remove_sparse(index)
                return
        node._own()
        node.scene._before_edit()
        indices = Attribute(node, path_name(parent))._element_indices()
        count = len(indices) - (index in indices)
        sizes = []
        for record, record_path in list(self._records()):
            if len(record_path) <= depth or record_path[:depth] != path[:depth]:
                continue
            level = record_path[depth]
            if level[0] != path[-1][0]:
                continue
            if level[1] is None:
                if len(record_path) == depth + 1 and record.size() is not None:
                    sizes.append(record)
                continue
            low, high = level[1]
            if not low <= index <= high:
                continue
            if low != high:
                raise NotImplementedError(f"removing {self} from a record of a range")
            node._record.remove_records([record])
        node._record.remove_records(sizes)
        if sizes:
            node._record.add_size(path_name(parent), count)
        node._forget_records()

    def _remove_sparse(self, index: int) -> None:
        name = self._path[0][0]
        lists = {}
        for element in Attribute(self.node, name)._element_indices():
            if element == index:
                continue
            child = self._spec.children[0] if self._spec is not None else ""
            held = Attribute(self.node, f"{name}[{element}].{child}")._sparse()
            lists[element] = sorted((held or {}).items())
        Attribute(self.node, name)._replace_sparse(lists)

    def _replace_sparse(self, lists: dict[int, list[tuple[int, float]]]) -> None:
        """Store the elements of the child multi of each element of a multi
        whose child is a sparse multi of numbers (`wl[n].w`), one record of
        sparse lists per run of elements, as Maya writes them, in place of
        the records that held them. With no lock or connection check."""
        spec = self._spec
        if spec is None or len(self._path) != 1 or not spec.multi:
            raise ValueError(f"{self} is no multi of the node")
        if len(spec.children) != 1:
            raise ValueError(f"{self} has no single child multi")
        child = spec.children[0]
        node = self.node
        node._own()
        node.scene._before_edit()
        node._record.remove_records([record for record, _ in self._records()])
        node._record.add_size(self.name, len(lists))
        indices = sorted(lists)
        start = 0
        while start < len(indices):
            end = start
            while end + 1 < len(indices) and indices[end + 1] == indices[end] + 1:
                end += 1
            run = [lists[index] for index in indices[start : end + 1]]
            name = f"{self.name}[{indices[start]}:{indices[end]}].{child}"
            node._record.add_sparse(name, run)
            start = end + 1
        node._forget_records()

    def _set_data(self, value: Any) -> None:
        kind = self._spec.kind if self._spec is not None else None
        if kind in ("matrix", "fltMatrix"):
            if not isinstance(value, Xform):
                if len(value) != 16:
                    raise ValueError(f"{self} takes 16 numbers")
                if not all(isinstance(number, Real) for number in value):
                    raise TypeError(f"{self} takes numbers")
                value = [float(number) for number in value]
            self._store_data(value)
            return
        if kind in ARRAY_SIZES:
            if not isinstance(value, list):
                raise TypeError(f"{self} takes a list")
            size = ARRAY_SIZES[kind]
            for item in value:
                numbers = item if size > 1 else (item,)
                if not isinstance(numbers, tuple) or len(numbers) != size:
                    raise ValueError(f"{self} takes tuples of {size} numbers")
                if not all(isinstance(number, Real) for number in numbers):
                    raise TypeError(f"{self} takes numbers")
            self._store_data(value, kind)
            return
        if kind in _DATA_KINDS and kind not in ("string", "stringArray"):
            raise NotImplementedError(f"setting {kind} values")
        if kind == "string" and not isinstance(value, str):
            raise TypeError(f"{self} takes a str")
        if kind == "stringArray" and not isinstance(value, list):
            raise TypeError(f"{self} takes a list of str")
        if self._store(value):
            return
        if kind == "string":
            self._add_record(value)
            return
        if kind == "stringArray":
            self._store_data(value, kind)
            return
        raise NotImplementedError(f"{self} has no record to store the value in")

    def _check_text(self, value: AttributeValue) -> None:
        """Refuse strings the file cannot store."""
        _record_type(value)
        texts: list[str]
        if isinstance(value, ReferenceEdits):
            texts = value.strings()
        elif isinstance(value, str):
            texts = [value]
        else:
            texts = value
        path = leaf_name(self.name) in file_attribute_names(self.node.type)
        for text in texts:
            self.node.scene._storage.check_text(text, path)

    def _store(self, value: AttributeValue) -> bool:
        """Write `value` into the attribute's own records of its type, with no
        lock or connection check. False when there are none."""
        self._check_text(value)
        record_type = _record_type(value)
        self.node._touch(self)
        self.node.scene._before_edit()
        stored = False
        for record in self._exact_records():
            if record.type == record_type:
                # Writing back the value read keeps the stored bytes
                if record.get_value() != value:
                    record.set_value(value)
                stored = True
        return stored

    def _add_record(self, value: list[float] | str | None) -> None:
        """Add a record for the attribute, with its present flags."""
        assert self._spec is not None  # set only with a spec
        self._add_record_with(value, self._current_flags())

    def _add_record_with(
        self, value: list[float] | str | None, flags: RecordFlags
    ) -> None:
        spec = self._spec
        assert spec is not None  # set only with a spec
        defaults = RecordFlags(False, spec.keyable, spec.channel_box)
        kinds = self._kinds(spec.short_name)
        self.node._record.add_record(
            path_name(self._path), spec.kind, kinds, value, flags, defaults
        )
        self.node._forget_records()

    def _to_file(
        self, value: Any, spec: AttributeSpec | None, internal: bool, limits: bool
    ) -> float:
        """A value in the scene's units as the file stores it. `TypeError` or
        `ValueError` for a number the attribute cannot hold, or with `limits`
        beyond the attribute's limits and enum fields."""
        kind = spec.kind if spec is not None else None
        if not isinstance(value, Real):
            raise TypeError(f"{self} takes numbers, not {value!r}")
        try:
            number = float(value)
        except OverflowError:
            raise ValueError(f"{value!r} is out of range for {self}") from None
        if not math.isfinite(number):
            raise ValueError(f"{self} takes finite numbers, not {value!r}")
        # Ranges are those of the internal units, the same for both formats
        scaled = number * self.node.scene.units.size(kind)
        if kind in _INT_RANGES and math.isfinite(scaled):
            low, high = _INT_RANGES[kind]
            fits = low <= round(scaled) <= high
        elif kind in FLOAT_KINDS:
            fits = abs(scaled) <= _FLOAT32_MAX
        else:
            fits = math.isfinite(scaled)
        if fits and limits and spec is not None:
            fits = _within_limits(spec, scaled)
        if not fits:
            raise ValueError(f"{value!r} is out of range for {self}")
        if internal:
            number = scaled
        if kind in INT_KINDS or kind == "bool":
            return float(round(number))
        return number

    def _is_connected(self) -> bool:
        """Whether a connection drives the attribute, one of its parents or children."""
        for attribute, _ in self.node.scene._driven_plugs(self.node):
            if _overlap(self._path, self.node._plug_path(attribute)):
                return True
        return False

    def _exact_records(self) -> list[AttributeRecord]:
        """Records of the attribute itself, not of a parent, child or wider range."""
        found = []
        for record, record_path in self._records():
            if record_path == self._path:
                found.append(record)
        return found

    # Flags

    def _stated_flags(self) -> tuple[dict[int, bool], bool | None, bool | None]:
        """Lock states by level of the attribute and its ancestors, then the
        keyable and channel box states the attribute's own records give last.

        Maya keeps keyable and channel box exclusive: turning one on turns the
        other off, and channel box wins in one record.
        """
        path = self._path
        depth = len(path)
        locks: dict[int, bool] = {}
        keyable = None
        channel_box = None
        for record, record_path in self._records():
            levels = len(record_path)
            if levels > depth or not _prefix_matches(path, record_path, levels - 1):
                continue
            name, index = path[levels - 1]
            record_name, record_index = record_path[-1]
            if name != record_name or not _same_plug(index, record_index):
                continue
            flags = record.flags
            if flags.locked is not None:
                locks[levels] = flags.locked
            if levels == depth:
                if flags.keyable is not None:
                    keyable = flags.keyable
                    if flags.keyable:
                        channel_box = False
                if flags.channel_box is not None:
                    channel_box = flags.channel_box
                    if flags.channel_box:
                        keyable = False
        return locks, keyable, channel_box

    @property
    def locked(self) -> bool:
        """True when the attribute or one of its compound or multi parents is locked."""
        return self._lock_level() > 0

    def _lock_level(self) -> int:
        """The length of the path of what locks the attribute, itself first
        and then its closest parent, 0 when nothing does."""
        levels = [level for level, on in self._stated_flags()[0].items() if on]
        for name, record in self.node.scene._driven_plugs(self.node):
            if record.locked and not record.next_available:
                path = self.node._plug_path(name)
                if path == self._path[: len(path)]:
                    levels.append(len(path))
        return max(levels, default=0)

    @locked.setter
    def locked(self, value: bool) -> None:
        # A locked parent keeps the attribute locked, as in Maya
        self._set_flags(RecordFlags(_flag(value), None, None))

    @property
    def keyable(self) -> bool:
        """Keyable. Turning it on turns `channel_box` off, as in Maya."""
        stated = self._stated_flags()[1]
        if stated is not None:
            return stated
        return self._spec is not None and self._spec.keyable

    @keyable.setter
    def keyable(self, value: bool) -> None:
        on = _flag(value)
        self._set_flags(RecordFlags(None, on, False if on else None))

    @property
    def channel_box(self) -> bool:
        """Shown in the channel box while not keyable. Turning it on turns
        `keyable` off, as in Maya."""
        stated = self._stated_flags()[2]
        if stated is not None:
            return stated
        return self._spec is not None and self._spec.channel_box

    @channel_box.setter
    def channel_box(self, value: bool) -> None:
        on = _flag(value)
        self._set_flags(RecordFlags(None, False if on else None, on))

    def _link(self, levels: int) -> ConnectionRecord | None:
        """The connection into the plug the first `levels` of the path name,
        which holds its lock when it has one."""
        path = self._path[:levels]
        for name, record in self.node.scene._driven_plugs(self.node):
            if self.node._plug_path(name) == path and not record.next_available:
                return record
        return None

    def _current_flags(self) -> RecordFlags:
        """The attribute's own lock, keyable and channel box states, the spec's
        where no record states them."""
        locks, keyable, channel_box = self._stated_flags()
        spec = self._spec
        if keyable is None:
            keyable = spec is not None and spec.keyable
        if channel_box is None:
            channel_box = spec is not None and spec.channel_box
        link = self._link(len(self._path))
        lock = locks.get(len(self._path), False) or (link is not None and link.locked)
        return RecordFlags(lock, keyable, channel_box)

    def _set_flags(self, flags: RecordFlags) -> None:
        if self._spec is None:
            raise NotImplementedError(f"no spec tells how to store {self}")
        # Maya takes flags on a whole multi, not on a child of one
        if self._unindexed_multi(len(self._path) - 1):
            raise ValueError(f"{self} needs an element index")
        # A range record's flags are the multi's, not its elements'
        if self._is_range():
            raise NotImplementedError(f"{self} is a range of elements")
        # Maya drops flags records of elements the node keeps (mesh `cp`)
        if self._in_internal_multi() and not self._number_leaves():
            raise NotImplementedError(f"{self} is kept by the node, not stored")
        current = self._current_flags()
        state = RecordFlags(
            current.locked if flags.locked is None else flags.locked,
            current.keyable if flags.keyable is None else flags.keyable,
            current.channel_box if flags.channel_box is None else flags.channel_box,
        )
        if state == current:
            # Setting the flags read keeps the stored bytes
            return
        # The records whose flags are this plug's, ranges included for a multi
        records = []
        name, index = self._path[-1]
        for record, record_path in self._records():
            if (
                record_path[:-1] == self._path[:-1]
                and record_path[-1][0] == name
                and _same_plug(index, record_path[-1][1])
            ):
                records.append(record)
        if self.node.is_referenced:
            self.node._note_flags(self, current, state)
        self.node.scene._before_edit()
        link = self._link(len(self._path))
        on_link = link is not None and not self.node.is_referenced
        if link is not None and flags.locked is not None:
            if on_link or not flags.locked:
                link.set_locked(flags.locked)
            if on_link and flags.locked:
                flags = flags._replace(locked=None)
        for record in records:
            record.set_flags(flags)
        if self._current_flags() != state:
            # A flags record of its own with the whole state. No record holds
            # the plug, or the records cannot hold the flag, like a lock on a
            # size record or keyable off on a `.mb` data record
            if on_link:
                state = state._replace(locked=False)
            self._add_record_with(None, state)
