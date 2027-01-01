"""`scriptNode`, the scripts a scene runs when it opens or renders."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from .edits import named, set_plug
from .flags import check_flags, strings
from .node_edits import create_named

if TYPE_CHECKING:
    from ..models.node import Node
    from .connections import Wiring
    from .names import Names

_TEXTS = {"beforeScript": "before", "afterScript": "after"}
_SET = (*_TEXTS, "scriptType", "sourceType", "ignoreReferenceEdits")


def _give(wiring: Wiring, node: Node, flags: dict[str, Any]) -> None:
    for flag, attribute in _TEXTS.items():
        if flag in flags:
            set_plug(wiring, node, attribute, str(flags[flag]))
    if "scriptType" in flags:
        kind = flags["scriptType"]
        if kind == 3:
            # Maya saves no such node, it writes the one of its interface
            raise NotImplementedError("scriptNode of the interface configuration")
        # Maya takes numbers it knows no script for
        node.attr("scriptType")._write(kind, bounded=False)
    if "sourceType" in flags:
        # Maya takes any other word for MEL
        set_plug(wiring, node, "sourceType", int(flags["sourceType"] == "python"))
    if flags.get("ignoreReferenceEdits"):
        set_plug(wiring, node, "ignoreReferenceEdits", True)


def script_node(
    names: Names,
    wiring: Callable[[], Wiring],
    args: tuple[Any, ...],
    flags: dict[str, Any],
) -> Any:
    """Makes a script node, or with `edit` and `query` changes or tells what
    one holds. Scripts are never run."""
    if not flags.get("query") and not flags.get("edit"):
        for word in strings(args):
            names.one(word)
        # Maya passes over the nodes named
        check_flags("scriptNode", flags, ("name", *_SET))
        node = create_named(names, wiring, "script", named(names, flags, "script"))
        _give(wiring(), node, flags)
        return names.name(node)
    words = strings(args)
    found = [names.one(word)[0] for word in words]
    if flags.get("query"):
        check_flags("scriptNode", flags, ("query", *_SET))
        if not words:
            raise RuntimeError("Multiple selections are not allowed with a query.")
        if len(words) > 1:
            raise TypeError("Too many objects or values.")
    else:
        check_flags("scriptNode", flags, ("edit", *_SET))
        if not set(_SET[:-1]) & set(flags):
            raise RuntimeError("No flags were found to edit.")
    if not found or any(node.type != "script" for node in found):
        raise RuntimeError("No script nodes were specified.")
    if not flags.get("query"):
        for node in found:
            _give(wiring(), node, flags)
        return None
    asked = [f for f in flags if f not in ("query", "ignoreReferenceEdits")]
    if len(asked) != 1:
        raise RuntimeError("One flag is required for a query.")
    if asked == ["sourceType"]:
        return "python" if found[0].attr("sourceType").value else "mel"
    if asked == ["scriptType"]:
        return found[0].attr("scriptType").value
    return found[0].attr(_TEXTS[asked[0]]).value
