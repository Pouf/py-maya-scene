"""The garbage collector kept off while a big scene is read."""

from __future__ import annotations

import gc
from contextlib import contextmanager
from typing import Generator


@contextmanager
def no_collection() -> Generator[None, None, None]:
    """Work that makes millions of objects and keeps most of them. The
    collector would go over them again and again with little to free, and
    what it does not free meanwhile goes once the work is done."""
    if not gc.isenabled():
        # Whoever turned it off turns it on again
        yield
        return
    gc.disable()
    try:
        yield
    finally:
        gc.enable()
