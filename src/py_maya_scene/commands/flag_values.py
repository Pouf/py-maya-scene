"""What Maya checks of the values of flags before a command runs, and the
numbers of values given as text with a unit."""

from __future__ import annotations

import math
from numbers import Real
from typing import TYPE_CHECKING, Any

from ..data.command_flags import FLAG_ARGUMENTS, FLAG_ARGUMENTS_2022
from ..units import measured
from .flags import long_flag

if TYPE_CHECKING:
    from ..units import Units

# What Maya's errors call the kinds of arguments
_WORDS = {
    "bool": "int",
    "unsigned": "int",
    "timeRange": "(time, [time])",
    "floatRange": "(float, [float])",
    "indexRange": "(index, [index])",
}
# Kinds given as text with a unit > the kind of that unit
_MEASURES = {"distance": "linear", "angle": "angle", "time": "time"}
_LAST_INT = 2**31 - 1


class _Refused(Exception):
    """A value of a type the flag does not take."""


def _got(value: Any) -> str:
    """The types of a value as Maya's errors write them."""
    if isinstance(value, (list, set, frozenset)):
        return "[ " + ", ".join(_got(item) for item in value) + " ]"
    if isinstance(value, tuple):
        return "( " + ", ".join(_got(item) for item in value) + " )"
    return type(value).__name__


def _sequence(value: Any) -> list[Any]:
    """The items of what stands for several values."""
    if isinstance(value, (str, bytes, dict)) or not hasattr(value, "__iter__"):
        raise _Refused
    return list(value)


def _one(units: Units, kind: str, value: Any) -> Any:
    """One value of a flag, text with a unit as a number of the scene's."""
    if kind == "string":
        if isinstance(value, bytes):
            return value.decode("utf-8")
        if value is None or isinstance(value, str):
            return value
        if isinstance(value, Real):
            return str(value)
        raise _Refused
    if isinstance(value, str) and kind in _MEASURES:
        number = measured(units, value, _MEASURES[kind])
        if number is None:
            raise _Refused
        return number
    if not isinstance(value, Real):
        raise _Refused
    if kind == "unsigned" and not 0 <= value <= _LAST_INT:
        raise _Refused
    if kind in ("int", "unsigned") and isinstance(value, float):
        return int(value) if math.isfinite(value) else value
    return value


def _range_text(units: Units, kind: str, text: str) -> tuple[Any, Any]:
    """The ends of `1:5`, None where it names none."""
    parts = text.split(":")
    if len(parts) > 2:
        raise _Refused
    ends = []
    for part in parts:
        end = None if not part else measured(units, part, "time")
        if part and (end is None or (kind != "time" and part[-1].isalpha())):
            raise _Refused
        ends.append(end)
    return ends[0], ends[-1]


def _range(units: Units, kind: str, value: Any) -> tuple[Any, ...]:
    """A range, one or two numbers or one text. Only times may be open with
    `None` or given as two texts."""
    if not isinstance(value, tuple) or not 1 <= len(value) <= 2:
        raise _Refused
    if len(value) == 1 and isinstance(value[0], str):
        return _range_text(units, kind, value[0])
    ends = []
    for end in value:
        if end is None and kind == "time" and len(value) == 2:
            ends.append(None)
        else:
            ends.append(_one(units, kind, end))
    return tuple(ends)


def _together(units: Units, kinds: list[str], value: Any) -> tuple[Any, ...]:
    """The values of a flag that takes several at once."""
    items = _sequence(value)
    if len(items) != len(kinds):
        raise _Refused
    return tuple(_one(units, kind, item) for kind, item in zip(kinds, items))


def _single(units: Units, kinds: list[str], value: Any) -> Any:
    """What a flag is given each time it is used."""
    if kinds[0].endswith("Range"):
        return _range(units, kinds[0][: -len("Range")], value)
    if len(kinds) > 1:
        return _together(units, kinds, value)
    return _one(units, kinds[0], value)


def _checked(units: Units, argument: str, value: Any) -> Any:
    """The value of a flag that takes an argument, a list of values for one
    that can be used several times."""
    kinds = argument.rstrip("+?").split()
    if "any" in kinds or "name" in kinds:
        # The command reads it
        return value
    try:
        return _single(units, kinds, value)
    except _Refused:
        if "+" not in argument:
            raise
    return [_single(units, kinds, item) for item in _sequence(value)]


def _is_switch(value: Any) -> bool:
    """Whether a value can turn a flag that takes no argument on or off."""
    if isinstance(value, int):
        return -_LAST_INT - 1 <= value <= _LAST_INT
    return isinstance(value, Real)


def flag_value(units: Units, shown: str, argument: str, value: Any) -> Any:
    """The value of a flag that takes an argument, `shown` its name as it was
    given, which Maya's error for a value it does not take tells."""
    if hasattr(value, "__next__"):
        value = list(value)
    try:
        return _checked(units, argument, value)
    except _Refused:
        kinds = [_WORDS.get(kind, kind) for kind in argument.rstrip("+?").split()]
        expected = f"( {', '.join(kinds)} )" if len(kinds) > 1 else kinds[0]
        raise TypeError(
            f"Invalid arguments for flag '{shown}'.  "
            f"Expected {expected}, got {_got(value)}"
        ) from None


def read_flags(
    units: Units, year: int, command: str, flags: dict[str, Any]
) -> dict[str, Any]:
    """The flags of a command by long name, with Maya's errors for the
    values it does not take. A flag that takes no argument is left out when
    it is off, as is one used no time (`[]`). A query asks for a flag that
    takes one argument whatever its value."""
    given = {}
    # Maya's errors name a flag as it was given
    shown = {}
    for name, value in flags.items():
        flag = long_flag(command, name)
        given[flag] = value
        shown[flag] = name
    arguments = FLAG_ARGUMENTS.get(command, {})
    if year <= 2022:
        arguments = {**arguments, **FLAG_ARGUMENTS_2022.get(command, {})}
    # The `query` of `optionVar` takes a name
    query = bool(given.get("query")) and "query" not in arguments
    found = {}
    for flag, value in given.items():
        argument = arguments.get(flag, "")
        if not argument or (query and "?" not in argument):
            if not _is_switch(value):
                if flag in ("edit", "query"):
                    raise TypeError(f"Argument to {flag} flag must be a boolean")
                when = " when query flag is set" if argument else ""
                raise TypeError(
                    f"Flag '{shown[flag]}' must be passed a boolean argument{when}"
                )
            if value:
                found[flag] = value
            elif len(argument.split()) == 1:
                found[flag] = True
            continue
        checked = flag_value(units, shown[flag], argument, value)
        if "+" in argument and isinstance(checked, list) and not checked:
            continue
        found[flag] = checked
    return found
