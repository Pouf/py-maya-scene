"""Node types read from the schema dumps of `scripts/mayapy/dump_schema.py`.
It imports no generated table, so the generator of those tables loads it
by path while they are out of date."""

from __future__ import annotations

import json
from typing import Any, NamedTuple

# Kind of value of an attribute, by numeric type, data type, then API type
NUMERIC_KINDS = {
    "kBoolean": "bool",
    "kByte": "byte",
    "kChar": "char",
    "kShort": "short",
    "kLong": "long",
    "kInt": "long",
    "kInt64": "int64",
    "kFloat": "float",
    "kDouble": "double",
    "k2Short": "short2",
    "k3Short": "short3",
    "k2Long": "long2",
    "k2Int": "long2",
    "k3Long": "long3",
    "k3Int": "long3",
    "k2Float": "float2",
    "k3Float": "float3",
    "k2Double": "double2",
    "k3Double": "double3",
    "k4Double": "double4",
}
DATA_KINDS = {
    "kString": "string",
    "kStringArray": "stringArray",
    "kMatrix": "matrix",
    "kDoubleArray": "doubleArray",
    "kIntArray": "Int32Array",
    "kPointArray": "pointArray",
    "kVectorArray": "vectorArray",
    "kMesh": "mesh",
    "kNurbsCurve": "nurbsCurve",
    "kNurbsSurface": "nurbsSurface",
    "kLattice": "lattice",
    "kComponentList": "componentList",
    "kFloatArray": "floatArray",
    "kAny": "any",
}
API_KINDS = {
    "kDoubleLinearAttribute": "linear",
    "kFloatLinearAttribute": "flinear",
    "kDoubleAngleAttribute": "angle",
    "kFloatAngleAttribute": "fangle",
    "kTimeAttribute": "time",
    "kEnumAttribute": "enum",
    "kMessageAttribute": "message",
    "kMatrixAttribute": "matrix",
    "kFloatMatrixAttribute": "fltMatrix",
    "kCompoundAttribute": "compound",
}
FLAGS = (
    ("k", "keyable"),
    ("c", "channelBox"),
    ("s", "storable"),
    ("i", "internal"),
)


def kind_of(api_type: str, details: dict[str, Any]) -> str:
    if "numeric" in details:
        return NUMERIC_KINDS.get(details["numeric"], "other")
    if "data" in details:
        return DATA_KINDS.get(details["data"], "data")
    return API_KINDS.get(api_type, "other")


def spec_text(attributes: dict[str, list[Any]]) -> str:
    entries = [attributes[short] for short in sorted(attributes)]
    return json.dumps(entries, separators=(",", ":"))


class SchemaTypes(NamedTuple):
    """The node types of one dump."""

    # Type id > type name
    ids: dict[int, str]
    # Type name > parent type name
    parents: dict[str, str]
    # Type name > short name > spec entry
    specs: dict[str, dict[str, list[Any]]]
    # Type name > (long name, short name) of the attributes it declares
    names: dict[str, set[tuple[str, str]]]
    # Type name > (short name, long name) of its `usedAsFilename` attributes
    file_attributes: dict[str, set[tuple[str, str]]]


def read_types(types: dict[str, Any]) -> SchemaTypes:
    """The node types of the `types` of a dump."""
    found = SchemaTypes({}, {}, {}, {}, {})
    declared = {n: i["attributes"] for n, i in types.items()}
    for name, info in types.items():
        type_id = int(info["id"], 16)
        # A `.mb` group's form type holds the id in 4 bytes
        if not 0 <= type_id < 2**32:
            raise ValueError(f"node type id {info['id']} of {name}")
        found.ids[type_id] = name
        # Every link of the chain, since some intermediate types like
        # THsurfaceShape are not listed as types of their own
        chain = info["inherited"] + [name]
        for parent, child in zip(chain, chain[1:]):
            found.parents[child] = parent
        for attribute in info["attributes"]:
            long_name, short_name, _, used_as_filename = attribute[:4]
            if used_as_filename:
                pair = (short_name, long_name)
                found.file_attributes.setdefault(name, set()).add(pair)
            found.names.setdefault(name, set()).add((long_name, short_name))
        # Parents are dumped by long name, maybe declared by an ancestor type
        chain_short_names = {}
        for current in chain:
            for attribute in declared.get(current, []):
                chain_short_names[attribute[0]] = attribute[1]
        for attribute in info["attributes"]:
            if len(attribute) < 7:
                continue
            _, short_name, api_type, _, array, parent, details = attribute
            flags = "a" if array else ""
            for letter, key in FLAGS:
                if details.get(key):
                    flags += letter
            entry = [
                short_name,
                kind_of(api_type, details),
                chain_short_names.get(parent) if parent else None,
                details.get("children"),
                details.get("default"),
                flags,
            ]
            # Hard limits of single numbers and enum fields, trailing ones
            # left out when missing
            tail = []
            for key in ("min", "max"):
                value = details.get(key)
                tail.append(value if isinstance(value, (int, float)) else None)
            tail.append(details.get("fields"))
            while tail and tail[-1] is None:
                tail.pop()
            found.specs.setdefault(name, {})[short_name] = entry + tail
    return found
