"""The flags of Maya commands, by long or short name."""

from __future__ import annotations

from typing import Any

from ..data.command_flags import COMMAND_FLAGS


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
