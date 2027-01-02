"""The flags of Maya commands, by long or short name."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..data.command_flags import COMMAND_FLAGS

if TYPE_CHECKING:
    from typing import Sequence

FAILED = "Command {} failed. Open Script Editor for details."
COMMAND_ERROR = "Maya command error"
NOT_ENOUGH = "Not enough objects or values."
CONFLICTING = "Conflicting flags were specified."


def long_flag(command: str, name: str) -> str:
    """The long name of a flag. A name Maya does not have raises
    `TypeError`, as it does in Maya."""
    names = COMMAND_FLAGS[command]
    if name in names.values():
        return name
    if name not in names:
        raise TypeError(f"Invalid flag '{name}'")
    return names[name]


def short_flag(command: str, flag: str) -> str:
    """The short name of a flag, given by its long one."""
    for short, long in COMMAND_FLAGS[command].items():
        if long == flag:
            return short
    return flag


def check_flags(command: str, flags: dict[str, Any], handled: tuple[str, ...]) -> None:
    """Refuse the flags of Maya the command does not handle yet."""
    for name in flags:
        if name not in handled:
            raise NotImplementedError(f"{command} flag {name}")


def check_no_history(
    command: str, flags: dict[str, Any], handled: tuple[str, ...], usual: bool = True
) -> None:
    """Refuse the flags a command does not handle, and history, which Maya
    makes with no flag when `usual`."""
    check_flags(command, flags, ("constructionHistory", *handled))
    if flags.get("constructionHistory", usual):
        raise NotImplementedError(f"{command} with history")


def several(value: Any) -> list[Any]:
    """What a flag that can be used several times is given each time."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def no_more(args: Sequence[Any], count: int = 0) -> None:
    """Raise Maya's error when a command is given more than `count` objects."""
    if len(args) > count:
        raise TypeError(f"Object {args[count]} is invalid")


def one_string(args: tuple[Any, ...]) -> str:
    """The one name a command takes, with Maya's error for several."""
    words = strings(args)
    if len(words) > 1:
        raise TypeError("Too many objects or values.")
    if not words:
        raise TypeError("Not enough objects for this command (expected at least 1).")
    return words[0]


def single(command: str, args: tuple[Any, ...]) -> str:
    """The one name a command is given, refused for another number of them."""
    words = strings(args)
    if len(words) != 1:
        raise NotImplementedError(f"{command} of {len(words)} objects")
    return words[0]


def strings(values: tuple[Any, ...]) -> list[str]:
    """Arguments as one list of strings, Maya takes names loose or in lists
    and passes over `None`."""
    found = []
    for value in values:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, (list, tuple, set)):
            found += strings(tuple(value))
        elif value is not None:
            raise TypeError(f"Object {value} is invalid")
    return found
