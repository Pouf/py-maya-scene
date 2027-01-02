from __future__ import annotations

import gc
from pathlib import Path

import pytest

import py_maya_scene
from py_maya_scene.collector import no_collection


def test_the_collector_is_on_again_after_a_failed_parse(tmp_path: Path) -> None:
    path = tmp_path / "not_a_scene.ma"
    path.write_bytes(b"nothing Maya wrote")
    assert gc.isenabled()
    with pytest.raises(ValueError):
        py_maya_scene.parse(path)
    assert gc.isenabled()


def test_a_collector_off_already_is_left_alone() -> None:
    """Another thread may turn the collector on again meanwhile."""
    gc.disable()
    try:
        with no_collection():
            gc.enable()
        assert gc.isenabled()
    finally:
        gc.enable()
