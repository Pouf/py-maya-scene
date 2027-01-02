"""Node types read from the schema dumps of `scripts/mayapy/dump_schema.py`,
for the generated tables and for plugin types added at run time."""

from __future__ import annotations

import json
from pathlib import Path

from ..data.attribute_specs import ATTRIBUTE_SPECS
from ..data.node_types import ATTRIBUTE_NAMES, FILE_ATTRIBUTES, PARENT_TYPES, TYPE_NAMES
from . import attribute_names, attribute_specs, file_attributes, type_details
from .schema_dump import read_types, spec_text

# Type name > type id, the reverse of TYPE_NAMES
TYPE_IDS = {name: type_id for type_id, name in TYPE_NAMES.items()}
# Plugin data type name > type id, the tag of its values in `.mb`
DATA_TYPE_IDS: dict[str, int] = {}


def add_node_types(path: str | Path) -> list[str]:
    """Add the node types of a schema dump that py_maya_scene does not know,
    plugin types mostly, and return their names.

    The dump comes from `scripts/mayapy/dump_schema.py`, run with the plugins
    named on its command line. Its optional `data_types` maps plugin data
    type names to their ids. A type whose name or id is known already is left
    as it is. Other JSON raises `ValueError`.
    """
    dump = json.loads(Path(path).read_text(encoding="ascii"))
    try:
        found = read_types(dump["types"])
        data_types = {}
        for name, text in dump.get("data_types", {}).items():
            data_types[name] = int(text, 16)
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        raise ValueError(f"{path} is not a schema dump") from error
    for name, type_id in data_types.items():
        if not 0 <= type_id < 2**32:
            raise ValueError(f"data type id {type_id} of {name}")
    for name, type_id in data_types.items():
        DATA_TYPE_IDS.setdefault(name, type_id)
    added = []
    for type_id, name in found.ids.items():
        if name in TYPE_IDS or type_id in TYPE_NAMES:
            continue
        TYPE_NAMES[type_id] = name
        TYPE_IDS[name] = type_id
        added.append(name)
    for child, parent in found.parents.items():
        PARENT_TYPES.setdefault(child, parent)
    for name in added:
        if name in found.specs:
            ATTRIBUTE_SPECS[name] = spec_text(found.specs[name])
        pairs = []
        for long, short in sorted(found.names.get(name, ())):
            if long != short:
                pairs.append(f"{short} {long}")
        if pairs:
            ATTRIBUTE_NAMES[name] = " ".join(pairs)
        if name in found.file_attributes:
            FILE_ATTRIBUTES[name] = tuple(sorted(found.file_attributes[name]))
    # Lookups made before may have found nothing for these types
    _clear_caches()
    return added


def _clear_caches() -> None:
    attribute_specs.attribute_specs.cache_clear()
    attribute_specs._declared.cache_clear()
    attribute_names._short_names.cache_clear()
    attribute_names._long_names.cache_clear()
    type_details.attribute_order.cache_clear()
    type_details.plugin_attributes.cache_clear()
    type_details.attribute_details.cache_clear()
    file_attributes.file_attribute_long_names.cache_clear()
    file_attributes.file_attribute_names.cache_clear()
    file_attributes.type_chain.cache_clear()
