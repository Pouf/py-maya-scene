"""py_maya_scene - Autodesk Maya scene file (.mb, .ma) reader and writer."""

from __future__ import annotations

from pathlib import Path

from .collector import no_collection
from .models import Scene
from .resolvers.schema import add_node_types
from .storage import read_storage

try:
    import importlib.metadata as importlib_metadata
except ImportError:
    import importlib_metadata  # ty: ignore[import-not-found]  # Python 3.7

try:
    __version__ = importlib_metadata.version("py-maya-scene")
except importlib_metadata.PackageNotFoundError:
    # Running from a source tree without an installed distribution.
    __version__ = "0.0.0"

__all__ = ["Scene", "add_node_types", "parse"]


@no_collection()
def parse(path: str | Path, load_references: bool = True) -> Scene:
    """Parse a Maya scene file, `.mb` or `.ma` (told apart by content, not extension).

    The references the scene loads are loaded too, at every depth, as Maya
    does when it opens the file. One whose file is missing or cannot be read
    is logged as a warning and stays unloaded. With `load_references` off
    only the file itself is read, which is enough to list or remap paths.
    """
    path = Path(path)
    data = path.read_bytes()
    scene = Scene(read_storage(data), path)
    scene._open(data, load_references)
    return scene
