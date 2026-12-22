"""`expression`: expression nodes made from their text, with the inputs,
outputs and conversions Maya connects, measured in Maya 2022 and 2025.
Maya evaluates expressions, `getAttr` refuses what they drive."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, NamedTuple

from ..resolvers.attribute_specs import NUMBER_KINDS
from .edits import _conversion, _end, _new_name, connect_attr, link, next_name
from .flags import check_flags, strings
from .key_edits import _driver
from .names import in_namespace
from .node_edits import _free_name

if TYPE_CHECKING:
    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Plug, Wiring

_TOKENS = re.compile(
    r"""(?P<space>\s+)
    |(?P<comment>//[^\n]*|/\*.*?\*/)
    |(?P<string>"[^"\\]*(?:\\.[^"\\]*)*")
    |(?P<command>`[^`]*`)
    |(?P<variable>\$\w+(?:\[\d+\])?(?:\.[xyz])?)
    |(?P<slot>\.[IO]\[\d+\])
    |(?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)
    |(?P<name>[|:]?[A-Za-z_]\w*(?:[|:][A-Za-z_]\w*)*(?:\.[A-Za-z_]\w*(?:\[\d+\])?)*)
    |(?P<operator><<|>>|\+\+|--|==|!=|<=|>=|&&|\|\||[-+*/%]=|.)""",
    re.VERBOSE | re.DOTALL,
)
_KEYWORDS = frozenset(
    "if else while for do switch case default break continue return int float "
    "string vector matrix true false on off yes no in".split()
)
# Functions whose answer only depends on their arguments, and functions of
# random numbers, which make Maya evaluate the expression at every frame
_PLAIN_FUNCTIONS = frozenset(
    "sin cos sqrt pow floor ceil min max abs clamp mag dot unit linstep "
    "smoothstep deg_to_rad rad_to_deg atan2 exp log sign noise".split()
)
_RANDOM_FUNCTIONS = frozenset(("rand", "gauss"))
_ASSIGNMENTS = ("=", "+=", "-=", "*=", "/=")
_STEPS = ("++", "--")
_OPENING = ("(", "[", "{", "<<")
_CLOSING = (")", "]", "}", ">>")
_UNIT_OPTIONS = {"all": 0, "none": 1, "angularOnly": 2}
_ANGLES = ("angle", "fangle")
_MISSING = "Attribute not found or variable missing '$':  "


class _Token(NamedTuple):
    kind: str
    text: str
    start: int
    end: int


class _Use(NamedTuple):
    """An attribute the text names, where, and when Maya meets it."""

    token: _Token
    key: tuple[int, int, int]
    written: bool
    twice: bool


def _tokens(text: str) -> list[_Token]:
    found = []
    for match in _TOKENS.finditer(text):
        kind = match.lastgroup
        assert kind is not None  # every alternative is named
        if kind not in ("space", "comment"):
            found.append(_Token(kind, match.group(), match.start(), match.end()))
    return found


def _end_of_value(tokens: list[_Token], position: int) -> int:
    """The token that ends the value assigned from `position` on, the end of
    its statement."""
    depth = 0
    for index in range(position, len(tokens)):
        text = tokens[index].text
        if text in _OPENING:
            depth += 1
        elif text in _CLOSING:
            depth -= 1
            if depth < 0:
                return index
        elif text == ";" and depth == 0:
            return index
    return len(tokens)


class _Parsed(NamedTuple):
    uses: list[tuple[_Use, Plug, Attribute]]
    # When Maya meets `time` or `frame` first, None for neither
    timed: tuple[int, int, int] | None
    # Whether a MEL command or a random number makes Maya evaluate the
    # expression at every frame
    every_frame: bool


def _parse(wiring: Wiring, text: str, holder: Node | None) -> _Parsed:
    tokens = _tokens(text)
    uses = []
    timed = None
    every_frame = not text.strip()
    for index, token in enumerate(tokens):
        if token.kind == "command":
            every_frame = True
            continue
        if token.kind != "name":
            continue
        after = tokens[index + 1].text if index + 1 < len(tokens) else ""
        before = tokens[index - 1].text if index else ""
        key = (index, 0, 0)
        if "." not in token.text:
            word = token.text
            if word in _KEYWORDS:
                continue
            if word in ("time", "frame"):
                if timed is None:
                    timed = key
                continue
            if after == "(":
                if word in _RANDOM_FUNCTIONS:
                    every_frame = True
                elif word not in _PLAIN_FUNCTIONS:
                    raise NotImplementedError(f"expression calling {word}")
                continue
            if holder is None:
                raise RuntimeError(_MISSING + word)
        written = after in _ASSIGNMENTS or after in _STEPS or before in _STEPS
        twice = written and after != "="
        if after in _ASSIGNMENTS:
            # Maya meets what is assigned before what it is assigned to
            key = (_end_of_value(tokens, index + 2), -1, -index)
        plug, attribute = _attribute(wiring, token.text, holder)
        uses.append((_Use(token, key, written, twice), plug, attribute))
    uses.sort(key=lambda use: use[0].key)
    return _Parsed(uses, timed, every_frame)


def _attribute(
    wiring: Wiring, text: str, holder: Node | None
) -> tuple[Plug, Attribute]:
    names = wiring.names
    if "." in text:
        node_name, _, attribute_name = text.partition(".")
        found = names.find(node_name)
        if len(found) > 1:
            raise RuntimeError(
                f"More than one attribute name matches.  Must use unique path name:  {text}"
            )
        if not found:
            raise RuntimeError(_MISSING + text)
        node_text = names.name(*found[0])
    else:
        assert holder is not None  # bare names are refused with no object
        node_text, attribute_name = names.name(holder), text
    try:
        return _end(wiring, f"{node_text}.{attribute_name}", "source")
    except RuntimeError:
        raise RuntimeError(_MISSING + text) from None


def _number(attribute: Attribute) -> bool:
    spec = attribute.spec
    return spec is not None and spec.kind in NUMBER_KINDS and not spec.children


def expression(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> str:
    if flags.get("query"):
        return _query(wiring, args, flags)
    check_flags(
        "expression",
        flags,
        ("string", "object", "name", "unitConversion", "shortNames"),
    )
    names = wiring.names
    text = str(flags.get("string") or "")
    holder = None
    if flags.get("object") is not None:
        found = names.find(str(flags["object"]))
        if len(found) > 1:
            raise NotImplementedError(
                f"expression -object {flags['object']}, a shared name"
            )
        holder = found[0][0] if found else None
    option = _UNIT_OPTIONS.get(str(flags.get("unitConversion", "all")))
    if option is None:
        raise NotImplementedError(
            f"expression -unitConversion {flags['unitConversion']}"
        )
    parsed = _parse(wiring, text, holder)
    if flags.get("object") is not None and holder is None:
        raise NotImplementedError(
            f"expression -object {flags['object']}, a missing node"
        )
    # The plugs it writes are its outputs, the others its inputs
    outputs: dict[str, int] = {}
    inputs: dict[str, int] = {}
    keys = {}
    for use, plug, _ in parsed.uses:
        keys.setdefault(wiring.name(plug, True), use.key)
    written = {wiring.name(plug, True) for use, plug, _ in parsed.uses if use.written}
    wrong = []
    for use, _, attribute in parsed.uses:
        if not _number(attribute):
            named = use.token.text.rpartition(".")[2]
            wrong.append(
                f"Attributes must be of float, integer, or boolean types:  {named}"
            )
        elif attribute.spec is not None and attribute.spec.kind == "time":
            raise NotImplementedError(f"expression of {use.token.text}, a time")
    if wrong:
        raise RuntimeError("\n".join(wrong))
    ends: dict[str, tuple[Plug, Attribute]] = {}
    controlled = []
    for use, plug, attribute in parsed.uses:
        name = wiring.name(plug, True)
        ends[name] = (plug, attribute)
        table = outputs if name in written else inputs
        table.setdefault(name, len(table))
        if name in written and _driver(wiring, attribute) is not None:
            controlled.append(
                "Attribute already controlled by an expression, keyframe, or "
                f"other connection: {use.token.text}"
            )
            if use.twice:
                controlled.append(controlled[-1])
    if controlled:
        raise RuntimeError("\n".join(controlled))
    given = str(flags.get("name") or "")
    if given.endswith("#"):
        # Maya numbers the name in place of `#`
        node_name = next_name(scene, _new_name(names, given[:-1]))
    elif given:
        node_name = _free_name(scene, _new_name(names, given), False, None)
    else:
        node_name = next_name(scene, in_namespace(names, "expression"))
    for name, index in outputs.items():
        plug, attribute = ends[name]
        if attribute.locked:
            raise RuntimeError(
                f"Connection not made: '{node_name}.output[{index}]' -> '{name}'.  "
                f"Destination is locked.\nConnection failed from "
                f"{node_name}.output[{index}] to {name}"
            )
    node = scene._create_node("expression", node_name, None)
    node.attr("ixp").value = _internal(text, parsed, inputs, outputs, wiring)
    if option:
        node.attr("uno").value = option
    # Maya connects the inputs, the outputs and the time in the order it
    # first meets one of each
    blocks = []
    if inputs:
        blocks.append((min(keys[name] for name in inputs), "input"))
    if outputs:
        blocks.append((min(keys[name] for name in outputs), "output"))
    if parsed.timed is not None:
        blocks.append((parsed.timed, "time"))
    blocks.sort()
    for _, block in blocks:
        if block == "time":
            connect_attr(scene, wiring, ("time1.outTime", f"{node_name}.time"), {})
            continue
        table = inputs if block == "input" else outputs
        for name, index in table.items():
            plug, attribute = ends[name]
            ours = f"{node_name}.{block}[{index}]"
            if block == "input":
                _wire(scene, wiring, name, ours, option, attribute)
            else:
                _wire(scene, wiring, ours, name, option, attribute)
    if parsed.timed is None and parsed.every_frame:
        connect_attr(scene, wiring, ("time1.outTime", f"{node_name}.time"), {})
    if holder is not None:
        connect_attr(
            scene,
            wiring,
            (f"{names.name(holder)}.message", f"{node_name}.objectMsg"),
            {},
        )
    return node_name


def _wire(
    scene: Scene,
    wiring: Wiring,
    source_text: str,
    destination_text: str,
    option: int,
    attribute: Attribute,
) -> None:
    """Connect an end of the expression, with the conversion node Maya puts
    for its unit option."""
    plug, source = _end(wiring, source_text, "source")
    other, destination = _end(wiring, destination_text, "destination")
    conversion = _conversion(scene, source, destination)
    kind = attribute.spec.kind if attribute.spec is not None else None
    if option == 1 or (option == 2 and kind not in _ANGLES):
        conversion = None
    link(scene, wiring, plug, source, other, destination, conversion)


def _internal(
    text: str,
    parsed: _Parsed,
    inputs: dict[str, int],
    outputs: dict[str, int],
    wiring: Wiring,
) -> str:
    """The text Maya stores, each attribute replaced by its input or output."""
    slots = {}
    for use, plug, _ in parsed.uses:
        name = wiring.name(plug, True)
        if name in outputs:
            slots[use.token.start] = (use.token.end, f".O[{outputs[name]}]")
        else:
            slots[use.token.start] = (use.token.end, f".I[{inputs[name]}]")
    pieces = []
    position = 0
    for start in sorted(slots):
        end, slot = slots[start]
        pieces.append(text[position:start])
        pieces.append(slot)
        position = end
    pieces.append(text[position:])
    return "".join(pieces).strip()


def _query(wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
    check_flags("expression", flags, ("query", "string", "object"))
    words = strings(args)
    if len(words) != 1:
        raise NotImplementedError("expression -query of the selection")
    node, _ = wiring.names.one(words[0])
    if node.type != "expression":
        raise NotImplementedError(f"expression -query of {words[0]}, a {node.type}")
    if flags.get("object"):
        holder = wiring.driver(node, "obm")
        if holder is None:
            raise NotImplementedError("expression -query -object with no object")
        return wiring.names.name(holder.node)
    if not flags.get("string"):
        raise NotImplementedError("expression -query of that flag")
    stored = node.attr("ixp").value or ""
    drivers: dict[str, str] = {}
    for _, source, destination in wiring.entries(node):
        if destination.node is node and destination.attribute.startswith("in["):
            drivers[".I" + destination.attribute[2:]] = _beyond(wiring, source, True)
        elif source.node is node and source.attribute.startswith("out["):
            drivers[".O" + source.attribute[3:]] = _beyond(wiring, destination, False)
    found = []
    position = 0
    for token in _tokens(stored):
        if token.kind != "slot":
            continue
        if token.text not in drivers:
            raise NotImplementedError(
                f"{words[0]} with {token.text} connected to nothing"
            )
        found.append(stored[position : token.start])
        found.append(drivers[token.text])
        position = token.end
    found.append(stored[position:])
    return "".join(found)


def _beyond(wiring: Wiring, plug: Plug, is_source: bool) -> str:
    """The plug past the conversion node between it and the expression."""
    if plug.node.type == "unitConversion":
        for _, source, destination in wiring.entries(plug.node):
            if is_source and destination.node is plug.node:
                return wiring.name(source, True)
            if not is_source and source.node is plug.node:
                return wiring.name(destination, True)
    return wiring.name(plug, True)
