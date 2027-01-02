"""What Maya checks of the objects a command is given before it runs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..resolvers.file_attributes import maya_year
from ..units import measured
from .flags import strings
from .names import parses
from .nodes import check_plug, indexed, plug_owners, unaliased

if TYPE_CHECKING:
    from typing import Callable

    from ..units import Units
    from .names import Names

_NOTHING_SELECTED = "Error retrieving default arguments"

# The commands that need objects, named or selected, one but for
# `attachCurve`. The others tell themselves that they have none.
_NEEDING = frozenset(
    """aimConstraint attachCurve bakeResults closeCurve copyKey cutKey duplicateCurve
    editDisplayLayerMembers exactWorldBoundingBox fitBspline instance keyframe
    listAttr loft makeIdentity normalConstraint objectCenter orientConstraint
    parent parentConstraint pasteKey pointConstraint pointOnPolyConstraint
    pointPosition poleVectorConstraint
    polyDelFacet polyExtrudeEdge polyExtrudeFacet polyMergeUV polyMergeVertex
    polyMoveVertex polyNormal polySmooth polySoftEdge polyToCurve polyTriangulate
    rebuildCurve rebuildSurface reorder reverseCurve reverseSurface
    scaleConstraint scaleKey selectKey setDrivenKeyframe setInfinity setKeyframe
    tangentConstraint transformLimits""".split()
)

# The commands that read the selection themselves, whether they are given an
# empty list or nothing. The others then have no object.
_READING_SELECTION = frozenset(
    """camera circle connectionInfo curve deformer displaySmoothness
    expression filterExpand ikHandle keyTangent move polyColorSet
    polyCreateFacet polyEditUV polyInfo polySelectSp polyUVSet polyUnite rotate
    scale showHidden sound spaceLocator xform""".split()
)

# The commands that take the DAG nodes selected and pass over the rest
ON_DAG = frozenset(
    """aimConstraint exactWorldBoundingBox instance makeIdentity normalConstraint
    objectCenter orientConstraint parent parentConstraint pointConstraint
    pointOnPolyConstraint poleVectorConstraint reorder scaleConstraint
    tangentConstraint transformLimits""".split()
)

# Those of them that take a single node
OF_ONE = frozenset("objectCenter transformLimits".split())

# The commands that Maya 2022 reads a word it cannot take for a name as a
# path for
_GIVEN_PATHS = frozenset(
    "delete group hide parent reorder select sets showHidden".split()
)

# The commands that take numbers before the objects, with what they measure
_AFTER_NUMBERS = {"move": "linear", "rotate": "angle", "scale": ""}


def _numbers_and_names(
    args: tuple[Any, ...], units: Units, kind: str
) -> tuple[list[float], list[str]]:
    """The three numbers that come first at most, as `move` takes them, then
    the names. A measure of `kind` in text, `1m`, counts as a number."""
    numbers: list[float] = []
    rest = list(args)
    while rest and len(numbers) < 3:
        given = rest[0]
        if isinstance(given, str) and kind:
            given = measured(units, given, kind)
        if not isinstance(given, (int, float)) or isinstance(given, bool):
            break
        numbers.append(float(given))
        rest.pop(0)
    if rest and isinstance(rest[0], (list, tuple)):
        if any(not isinstance(word, str) for word in rest[0]):
            raise TypeError(f"Object {rest[0]} is invalid")
    if rest and isinstance(rest[0], str) and rest[0][:1].isdigit():
        # Told before a number after it
        raise TypeError(f"Object {rest[0]} is invalid")
    return numbers, strings(tuple(rest))


def _check_there(names: Names, command: str, word: str) -> None:
    """Raise Maya's error for a word that names nothing."""
    name, dot, _ = word.partition(".")
    try:
        if word and not parses(name):
            raise TypeError(f"Object {word} is invalid")
        if dot:
            check_plug(word)
    except TypeError:
        year = maya_year(names.scene.version)
        if command in _GIVEN_PATHS and year < 2025 and "[" not in word:
            raise ValueError(f"Invalid path '{word}'.") from None
        raise
    if not dot:
        if not names.find(name):
            raise ValueError(f"No object matches name: {word}")
        return
    try:
        owners, parts = plug_owners(names, word)
    except (NotImplementedError, TypeError):
        # The command refuses a plug it cannot read
        return
    rest = word.partition(".")[2]
    if parts or not rest:
        return
    if not any(indexed(node, unaliased(node, rest)) for node, _ in owners):
        # A plug through a multi with no index
        raise ValueError(f"No object matches name: {word}")


def of_dag(command: str, words: list[str], flags: dict[str, Any]) -> tuple[str, ...]:
    """What a command of `ON_DAG` takes of the DAG nodes selected."""
    missing = not words and not flags.get("query") and not flags.get("edit")
    if missing or (len(words) > 1 and command in OF_ONE):
        raise TypeError(_NOTHING_SELECTED)
    return tuple(words)


def objects(
    names: Names,
    command: str,
    args: tuple[Any, ...],
    flags: dict[str, Any],
    selected: Callable[[], bool],
) -> tuple[Any, ...]:
    """The objects a command is given, checked as Maya does before it runs.
    Each must be there, and a command that takes some needs them named or
    selected. `None` counts as an empty list, which is no object and not
    what is selected."""
    numbers: list[float] = []
    if command in _AFTER_NUMBERS:
        args = tuple(arg for arg in args if arg is not None)
        units = names.scene.units
        numbers, words = _numbers_and_names(args, units, _AFTER_NUMBERS[command])
    else:
        words = strings(args)
    for word in words:
        _check_there(names, command, word)
    least = 0
    if command in _NEEDING:
        least = 2 if command == "attachCurve" else 1
    if not args and (flags.get("query") or flags.get("edit")):
        # Maya then tells that there is nothing to query or edit
        least = 0
    if least and not args:
        if not selected():
            raise TypeError(_NOTHING_SELECTED)
    elif len(words) < least:
        raise TypeError(
            f"Not enough objects for this command (expected at least {least})."
        )
    if words or numbers:
        return (*numbers, *words)
    if not args or command in _READING_SELECTION:
        return ()
    return ([],)
