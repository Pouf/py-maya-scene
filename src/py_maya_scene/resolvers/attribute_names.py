"""Short and long names of attributes, each from the other."""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

from ..data.node_types import ATTRIBUTE_NAME_CHANGES, ATTRIBUTE_NAMES
from .file_attributes import changes_for, type_chain

_NAME = re.compile(r"[^.\[\]]+")


@lru_cache(maxsize=None)
def _short_names(node_type: str, version: str) -> dict[str, str]:
    """Long name > short name of the attributes of `node_type` whose names differ,
    with the names the Maya `version` gives them."""
    names: dict[str, str] = {}
    for current in type_chain(node_type):
        words = ATTRIBUTE_NAMES.get(current, "").split()
        renamed = _renamed(current, version)
        pairs = []
        for short, long_name in zip(words[::2], words[1::2]):
            pairs.append((short, renamed.get(short, long_name)))
        # A long name the type gives to two attributes names neither
        counts = Counter(long_name for _, long_name in pairs)
        for short, long_name in pairs:
            if counts[long_name] == 1:
                names[long_name] = short
    return names


def _renamed(node_type: str, version: str) -> dict[str, str]:
    """Short name > long name of the attributes of the type the Maya `version`
    names otherwise than the newest one."""
    changes = changes_for(ATTRIBUTE_NAME_CHANGES, version) if version else None
    if changes is None:
        return {}
    words = ATTRIBUTE_NAME_CHANGES[changes].get(node_type, "").split()
    return dict(zip(words[::2], words[1::2]))


def short_attribute_name(
    node_type: str,
    name: str,
    added: dict[str, str] | None = None,
    version: str = "",
) -> str:
    """`name` with each long name of an attribute of `node_type` made short
    (`uvSet[0].uvSetName` > `uvst[0].uvsn`). `added` maps the long names of
    the node's added attributes to their short names. `version` is the Maya
    version the long names are of, the newest one known when empty."""
    short_names = _short_names(node_type, version)
    added = added or {}

    def short(match: re.Match[str]) -> str:
        word = match[0]
        return added[word] if word in added else short_names.get(word, word)

    return _NAME.sub(short, name)


@lru_cache(maxsize=None)
def _long_names(node_type: str, version: str) -> dict[str, str]:
    """Short name > long name of the attributes of `node_type` whose names differ,
    with the names the Maya `version` gives them."""
    names: dict[str, str] = {}
    # A type's own attribute wins over one of a parent type with its short name
    for current in reversed(type_chain(node_type)):
        words = ATTRIBUTE_NAMES.get(current, "").split()
        names.update(zip(words[::2], words[1::2]))
        names.update(_renamed(current, version))
    return names


def long_attribute_name(
    node_type: str,
    name: str,
    added: dict[str, str] | None = None,
    version: str = "",
) -> str:
    """`name` with each short name of an attribute of `node_type` made long
    (`uvst[0].uvsn` > `uvSet[0].uvSetName`). `added` maps the short names of
    the node's added attributes to their long names. `version` is the Maya
    version to take the long names of, the newest one known when empty."""
    long_names = _long_names(node_type, version)
    added = added or {}

    def long_name(match: re.Match[str]) -> str:
        word = match[0]
        return added[word] if word in added else long_names.get(word, word)

    return _NAME.sub(long_name, name)


# Names Maya gives that do not come from the long name, by node type,
# measured in Maya 2022 and 2025
_NICE_NAMES = {
    "pairBlend": {
        "translateXMode": "Translate X Mode",
        "translateYMode": "Translate Y Mode",
        "translateZMode": "Translate Z Mode",
    },
    "polyMergeVert": {"distance": "Distance Threshold", "texture": "Merge UVs"},
    "polySewEdge": {"texture": "Merge UVs"},
    "polyReduce": {
        "termination": "Reduction Method",
        "keepBorder": "Preserve Borders",
        "keepBorderWeight": "Preserve Borders Weight",
        "keepMapBorder": "Preserve UV Borders",
        "keepMapBorderWeight": "Preserve UV Borders Weight",
        "keepColorBorder": "Preserve Color Borders",
        "keepColorBorderWeight": "Preserve Color Borders Weight",
        "keepFaceGroupBorder": "Preserve Material Borders",
        "keepFaceGroupBorderWeight": "Preserve Material Borders Weight",
        "keepHardEdge": "Preserve Hard Edges",
        "keepHardEdgeWeight": "Preserve Hard Edges Weight",
        "keepCreaseEdge": "Preserve Crease Edges",
        "keepCreaseEdgeWeight": "Preserve Crease Edges Weight",
        "keepQuadsWeight": "Preserve Quads",
    },
    "timeEditor": {"nextClipId": "Next Clip ID"},
    "poseInterpolator": {
        "isIndependent": "Independent",
        "poseFalloff": "Gaussian Falloff",
    },
    "sweepMeshCreator": {
        "patternNumberOfElements": "Pattern Number of Elements",
        "automaticRoll": "Flow",
    },
    "sweepProfileConverter": {
        "cachedLocalZCompoundArray": "Cached Local Z Compound Array",
        "cachedLocalZNodeUUID": "Cached Local Z Vector",
    },
}


def nice_attribute_name(node_type: str, long_name: str) -> str:
    """The name Maya shows of an attribute of a node type, `Translate X` for
    `translateX`. A space goes after each small letter another character
    follows."""
    known = _NICE_NAMES.get(node_type, {}).get(long_name)
    if known is not None:
        return known
    if "_" in long_name:
        # Maya keeps the underscore for its own types and not for plugins
        raise NotImplementedError(f"the nice name of {node_type}.{long_name}")
    words = re.sub(r"(?<=[a-z])(?=[^a-z])", " ", long_name)
    return words[:1].upper() + words[1:]


def nice_added_name(long_name: str) -> str:
    """The name Maya shows of an attribute a file adds with no nice name,
    where an underscore ends a word too."""
    words = re.sub(r"(?<=[a-z])(?=[^a-z_])", " ", long_name).replace("_", " ")
    return " ".join(word[:1].upper() + word[1:] for word in words.split())
