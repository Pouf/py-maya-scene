"""The flags of Maya commands, by long or short name."""

from __future__ import annotations

from typing import Any

from ..data.command_flags import COMMAND_FLAGS

FAILED = "Command {} failed. Open Script Editor for details."


def long_flags(command: str, flags: dict[str, Any]) -> dict[str, Any]:
    """`flags` by long name. A name Maya does not have raises `TypeError`,
    as it does in Maya."""
    names = COMMAND_FLAGS[command]
    known = set(names.values())
    found = {}
    for name, value in flags.items():
        long_name = name if name in known else names.get(name)
        if long_name is None:
            raise TypeError(f"Invalid flag '{name}'")
        found[long_name] = value
    return found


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


def pairs(value: Any) -> list[tuple[Any, Any]]:
    """The pairs given to a flag Maya takes several times, one pair or a
    list of them."""
    if value is None:
        return []
    items = list(value)
    if len(items) == 2 and not isinstance(items[0], (list, tuple)):
        return [(items[0], items[1])]
    found = []
    for item in items:
        first, second = item
        found.append((first, second))
    return found


def numbers_and_names(args: tuple[Any, ...]) -> tuple[list[float], list[str]]:
    """The numbers that come first, as `move` takes them, then the names."""
    numbers = []
    rest = list(args)
    while rest and isinstance(rest[0], (int, float)) and not isinstance(rest[0], bool):
        numbers.append(float(rest.pop(0)))
    return numbers, strings(tuple(rest))


def one_string(args: tuple[Any, ...]) -> str:
    """The one name a command takes, with Maya's error for several."""
    words = strings(args)
    if len(words) > 1:
        raise TypeError("Too many objects or values.")
    (word,) = words
    return word


def single(command: str, args: tuple[Any, ...]) -> str:
    """The one name a command is given, refused for another number of them."""
    words = strings(args)
    if len(words) != 1:
        raise NotImplementedError(f"{command} of {len(words)} objects")
    return words[0]


def strings(values: tuple[Any, ...]) -> list[str]:
    """Arguments as one list of strings, Maya takes names loose or in lists."""
    found = []
    for value in values:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, (list, tuple)):
            found += strings(tuple(value))
        else:
            raise TypeError(f"a name must be a str, not {type(value).__name__}")
    return found
