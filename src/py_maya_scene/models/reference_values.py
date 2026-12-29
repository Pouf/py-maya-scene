"""The values reference edits set, as the arguments of a `setAttr`."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NamedTuple

from ..ascii.values import (
    array_words,
    matrix_words,
    read_array,
    read_matrix,
    strings_words,
)
from ..attribute_paths import path_name
from ..binary.scene_chunks import ARRAY_SIZES
from ..mel import float_literal, number, number_literal, quote, unquote
from ..resolvers.attribute_names import long_attribute_name
from ..resolvers.attribute_specs import FLOAT_KINDS, NUMBER_KINDS
from ..resolvers.type_details import attribute_order

if TYPE_CHECKING:
    from ..attribute_paths import Component
    from ..resolvers.attribute_specs import AttributeSpec
    from .attribute import Attribute
    from .node import Node

_WORD = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|[^\s"]+', re.S)
_NUMBERS = re.compile(r"(?:double|float|long|short)[234]")
_DOUBLE_KINDS = frozenset(("double", "linear", "angle", "time"))
_MATRICES = ("matrix", "fltMatrix")


def _type_word(node: Node, spec: AttributeSpec) -> str | None:
    """The `-type` that sets the children of a compound at once."""
    kinds = set()
    for child in spec.children:
        child_spec = node._specs().get(child)
        kinds.add(None if child_spec is None else child_spec.kind)
    count = len(spec.children)
    if count not in (2, 3, 4):
        return None
    if kinds <= _DOUBLE_KINDS:
        return f"double{count}"
    if kinds <= FLOAT_KINDS:
        return f"float{count}"
    if kinds in ({"long"}, {"short"}):
        return f"{kinds.pop()}{count}"
    return None


def check_edit(attribute: Attribute) -> None:
    """Refuse a value of a referenced node no edit is known to hold."""
    spec = attribute._spec
    if spec is not None and not (spec.multi and attribute._path[-1][1] is None):
        if spec.kind in NUMBER_KINDS or spec.kind in ARRAY_SIZES:
            return
        if spec.kind in ("string", "stringArray", *_MATRICES):
            return
        if spec.children and attribute._is_numeric():
            return
    raise NotImplementedError(f"changing {attribute} of a referenced file")


def edit_name(attribute: Attribute) -> str:
    """An attribute as reference edits name it, by its long name, without
    the compounds above it."""
    node = attribute.node
    added = {short: long for long, short in node._added_names.items()}
    path = _from_element(attribute._path)
    return long_attribute_name(node.type, path_name(path), added, node.scene.version)


def _from_element(path: list[Component]) -> list[Component]:
    """A path from its first element on, or its last level alone."""
    start = 0
    while start + 1 < len(path) and path[start][1] is None:
        start += 1
    return path[start:]


def _literal(value: float, spec: AttributeSpec) -> str:
    return (float_literal if spec.kind in FLOAT_KINDS else number_literal)(value)


def _typed(attribute: Attribute, value: Any) -> tuple[str | None, str]:
    """The `-type` of the `setAttr` that sets a value, None for a number, and
    the words of the value."""
    spec = attribute._spec
    assert spec is not None  # checked when the plug was set
    if spec.kind in NUMBER_KINDS:
        return None, _literal(value, spec)
    if spec.kind == "string":
        return "string", quote(value or "")
    if spec.kind == "stringArray":
        return "stringArray", strings_words(value)
    if spec.kind in _MATRICES:
        return "matrix", matrix_words(value)
    if spec.kind in ARRAY_SIZES:
        return spec.kind, array_words(spec.kind, value)
    numbers = []
    for item, child in zip(value, spec.children):
        numbers.append(_literal(item, attribute.node._specs()[child]))
    return _type_word(attribute.node, spec), " ".join(numbers)


def _arguments(type_word: str | None, words: list[str], flags: list[str]) -> str:
    parts = list(flags)
    if type_word is not None:
        parts.append(f'-type "{type_word}"')
    return "".join(f" {part}" for part in [*parts, *words])


def _children(attribute: Attribute) -> list[Attribute]:
    assert attribute._spec is not None  # a compound has one
    found = []
    for child in attribute._spec.children:
        path = [*attribute._path, (child, None)]
        found.append(attribute.node.attr(path_name(path)))
    return found


def touch_numbers(node: Node, names: list[str]) -> None:
    """Count the values of the attributes named that hold one number as set."""
    specs = node._specs()
    for name in names:
        attribute = node.attr(name)
        spec = attribute._spec
        if spec is None or spec.kind not in NUMBER_KINDS:
            continue
        if not any(specs[short].multi for short, _ in attribute._path):
            node._touch(attribute)


def _states(attribute: Attribute) -> list[str]:
    """The flags for the keyable and channel box states of a plug that its
    edits say, where they are not those of the attribute. An added attribute
    counts as neither, and the visibility of a shape as keyable."""
    node = attribute.node
    short_name = attribute._path[-1][0]
    keyable = channel_box = False
    if node._added(short_name) is None:
        assert attribute._spec is not None  # checked when the plug was set
        keyable, channel_box = attribute._spec.keyable, attribute._spec.channel_box
        if short_name == "v" and node.is_dag:
            keyable = True
    flags = []
    if attribute.keyable != keyable:
        flags.append(f"-k {int(attribute.keyable)}")
    if attribute.channel_box and not channel_box:
        flags.append("-cb 1")
    return flags


class Driven(NamedTuple):
    """What a plug that something drives shows. `takes` tells whether a value
    can be set over what drives it, and `held` whether it shows one. `value`
    is None when it is not known."""

    takes: bool
    value: Any
    held: bool


class _Set(NamedTuple):
    """A plug an edit is about, with its value when the edit tells one."""

    plug: Attribute
    told: bool
    value: Any = None
    held: bool = False
    # The children whose value is held
    held_children: tuple[Attribute, ...] = ()
    # Whether every child of a compound was set
    whole: bool = True


def _driven(attribute: Attribute) -> Driven | None:
    """What a plug shows of what drives it, None when nothing does."""
    if not attribute._is_connected():
        return None
    return attribute.node.scene.cmds._driven(attribute)


def _set(attribute: Attribute, over: bool, alone: bool = True) -> _Set:
    """A plug that was set, `over` what drove it or not. A connected one
    shows no value but the one set over a curve or a constraint."""
    driven = _driven(attribute)
    if driven is None:
        return _Set(attribute, True, attribute.value)
    if not over or driven.value is None or not (alone or driven.takes):
        return _Set(attribute, False)
    return _Set(attribute, True, driven.value, driven.held)


def _compound_sets(whole: Attribute, touched: dict[str, bool]) -> list[_Set]:
    """The sets of a compound of numbers, by the children that were set. Maya
    sets it whole, but child by child when one of them is locked or
    connected to something no value can be set over."""
    assert whole._spec is not None  # a compound has one
    children = _children(whole)
    apart = _type_word(whole.node, whole._spec) is None
    if not apart and not whole.locked and not whole._is_connected():
        if not any(child.locked for child in children):
            every = len(touched) == len(children)
            return [_Set(whole, True, whole.value, whole=every)]
    values = []
    held = []
    free = False
    for child in children:
        driven = _driven(child)
        apart = apart or child.locked
        if driven is None:
            values.append(child.value)
            free = True
            continue
        apart = apart or not driven.takes or driven.value is None
        values.append(driven.value)
        free = free or touched.get(child.name, False)
        if driven.held:
            held.append(child)
    if not apart:
        return [_Set(whole, free, tuple(values), False, tuple(held if free else ()))]
    found = []
    for child in children:
        if child.name in touched:
            found.append(_set(child, touched[child.name], alone=False))
    return found


def _lines(one: _Set, untyped: bool = False) -> list[tuple[str, str]]:
    """The edits of a plug, its long name and the arguments of each."""
    plug = one.plug
    states = [(each, _states(each)) for each in [plug, *_children(plug)]]
    lines = []
    if one.told:
        flags = ["-av"] if one.held else []
        flags += states.pop(0)[1]
        type_word, words = _typed(plug, one.value)
        if untyped:
            type_word = None
        lines.append((edit_name(plug), _arguments(type_word, [words], flags)))
    lines += [(edit_name(child), " -av") for child in one.held_children]
    for each, flags in states:
        if flags:
            lines.append((edit_name(each), " " + " ".join(flags)))
    return lines


def _element_lines(elements: list[_Set]) -> list[tuple[str, str]]:
    """The edits of elements of a multi, by index. When it has several
    elements their number comes first, or with a range of them all. Maya
    sets numbers in a row as a range, by short name, but for three doubles.
    It gives no type to compounds set whole when one run that does not start
    at 0 holds every element."""
    node = elements[0].plug.node
    path = elements[0].plug._path
    multi = node.attr(path_name([*path[:-1], (path[-1][0], None)]))
    assert multi._spec is not None  # checked when the elements were set
    size = f"-s {len(multi._element_indices())}"
    ranged = multi._spec.kind in NUMBER_KINDS
    if multi._spec.children:
        ranged = _type_word(node, multi._spec) not in (None, "double3")
    runs: list[list[_Set]] = []
    for one in elements:
        index = one.plug._path[-1][1]
        assert index is not None  # an element
        if ranged and runs and one.told and not one.held:
            last = runs[-1][-1]
            before = last.plug._path[-1][1]
            if last.told and not last.held and before == (index[0] - 1, index[0] - 1):
                runs[-1].append(one)
                continue
        runs.append([one])
    start = elements[0].plug._path[-1][1]
    untyped = ranged and start != (0, 0) and size == f"-s {len(runs[0])}"
    untyped = untyped and all(one.whole for one in elements)
    lines = []
    if size not in ("-s 0", "-s 1", f"-s {len(runs[0])}"):
        lines.append((edit_name(multi), f" {size}"))
    for run in runs:
        if len(run) == 1:
            lines += _lines(run[0], untyped)
            continue
        first, last = run[0].plug, run[-1].plug
        flags = [size] if size == f"-s {len(run)}" else []
        states = _states(first)
        flags += states
        type_word = None
        numbers = []
        for one in run:
            type_word, words = _typed(one.plug, one.value)
            numbers.append(words)
        if untyped:
            type_word = None
        start, end = first._path[-1][1], last._path[-1][1]
        assert start is not None and end is not None  # elements
        ranged_path = [
            *_from_element(first._path)[:-1],
            (path[-1][0], (start[0], end[0])),
        ]
        name = path_name(ranged_path)
        lines.append((name, _arguments(type_word, numbers, flags)))
        if states:
            said = " " + " ".join(states)
            for plug in [multi, *(one.plug for one in run)]:
                lines.append((edit_name(plug), said))
    return lines


def value_edits(node: Node, touched: dict[str, bool]) -> list[tuple[str, str]]:
    """The plugs the edits of a node set and the arguments of each, in the
    order of its attributes, from the plugs that were set, each with whether
    it was set over what drove it."""
    compounds: dict[str, dict[str, bool]] = {}
    found = []
    for name, over in touched.items():
        attribute = node.attr(name)
        path = attribute._path
        spec = attribute._spec
        assert spec is not None  # checked when the plug was set
        if spec.children:
            held = compounds.setdefault(path_name(path), {})
            for child in _children(attribute):
                held[child.name] = over or held.get(child.name, False)
            continue
        above = node._specs().get(path[-2][0]) if len(path) > 1 else None
        if above is None or path[-1][1] is not None or _type_word(node, above) is None:
            found.append(_set(attribute, over))
            continue
        held = compounds.setdefault(path_name(path[:-1]), {})
        held[attribute.name] = over or held.get(attribute.name, False)
    for name, children in compounds.items():
        found += _compound_sets(node.attr(name), children)
    order: dict[str, int] = {}
    for position, short in enumerate(attribute_order(node.type, node.scene.version)):
        order.setdefault(short, position)
    for position, short in enumerate(node._added_names.values(), len(order)):
        order[short] = position
    groups: dict[Any, list[_Set]] = {}
    for one in found:
        # The elements of one multi go together
        path = one.plug._path
        indices = tuple(-1 if index is None else index[0] for _, index in path[:-1])
        key = (
            order.get(path[-1][0], len(order)),
            indices,
            path_name([*path[:-1], (path[-1][0], None)]),
        )
        groups.setdefault(key, []).append(one)
    edits = []
    for key in sorted(groups):
        group = groups[key]
        if group[0].plug._path[-1][1] is None:
            for one in group:
                edits += _lines(one)
            continue
        group.sort(key=lambda one: one.plug._path[-1][1] or (0, 0))
        edits += _element_lines(group)
    return edits


def _write_elements(attribute: Attribute, numbers: list[float]) -> None:
    """Set a range of elements from the numbers of an edit."""
    first, last = attribute._path[-1][1] or (0, 0)
    count = last - first + 1
    size = len(numbers) // count
    if size * count != len(numbers):
        raise ValueError(f"{len(numbers)} numbers for {attribute}")
    values: list[Any] = list(numbers)
    if size > 1:
        starts = range(0, len(numbers), size)
        values = [tuple(numbers[start : start + size]) for start in starts]
    attribute._write_range(values)


def apply_value(attribute: Attribute, arguments: str) -> None:
    """Set a plug from the arguments of a `setAttr` edit, with no check of
    its lock."""
    words = _WORD.findall(arguments)
    value_type = None
    values = []
    position = 0
    while position < len(words):
        word = words[position]
        if word == "-type":
            value_type = unquote(words[position + 1])
            position += 2
        elif word.startswith("-") and word[1:2].isalpha():
            position += 1 if word in ("-av", "-alteredValue") else 2
        else:
            values.append(word)
            position += 1
    if value_type == "attributeAlias":
        names = [unquote(word) for word in values[1:]]
        attribute.node.scene._set_aliases(attribute.node, names)
        return
    if not values:
        return
    value: Any
    if value_type is None or _NUMBERS.fullmatch(value_type):
        numbers = [number(word) for word in values]
        if attribute._is_range():
            _write_elements(attribute, numbers)
            return
        value = numbers[0] if len(numbers) == 1 else tuple(numbers)
    elif value_type == "string":
        value = unquote(values[0])
    elif value_type == "stringArray":
        value = [unquote(word) for word in values[1:]]
    elif value_type in _MATRICES:
        value = read_matrix(values)
    elif value_type in ARRAY_SIZES:
        size = ARRAY_SIZES[value_type]
        value = read_array(values, size)
        if size > 1:
            starts = range(0, len(value), size)
            value = [tuple(value[start : start + size]) for start in starts]
    else:
        raise NotImplementedError(f"{value_type} values of reference edits")
    # Files hold the elements a node keeps, the tweaks of a mesh, as edits too
    attribute._write(value, kept=True)
