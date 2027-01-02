"""The length of wave files, which `audio` nodes play."""

from __future__ import annotations


def wave_seconds(path: str) -> float | None:
    """How long a wave file lasts, None for a file of another kind."""
    with open(path, "rb") as stream:
        head = stream.read(12)
        if head[:4] != b"RIFF" or head[8:] != b"WAVE":
            if head[:4] == b"FORM":
                raise NotImplementedError(f"the length of {path}, not a wave file")
            return None
        rate = block = 0
        while True:
            chunk = stream.read(8)
            if len(chunk) < 8:
                return None
            size = int.from_bytes(chunk[4:], "little")
            if chunk[:4] == b"fmt ":
                data = stream.read(size + size % 2)
                rate = int.from_bytes(data[4:8], "little")
                block = int.from_bytes(data[12:14], "little")
            elif chunk[:4] == b"data":
                if not rate or not block:
                    return None
                return size // block / rate
            else:
                stream.seek(size + size % 2, 1)
