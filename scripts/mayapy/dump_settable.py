# -*- coding: utf-8 -*-
"""Record the attributes `listAttr -settable` leaves out for each node type
and those `listAttr -array` lists (`maya<version>_settable.jsonl`).

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_settable.py build/schema

Maya keeps whether an attribute is settable or an array with the attribute,
and no other query tells it, so a node of each type is created and asked. Only the
types `dump_node_creation.py` created with no error are tried, from its
`maya<version>_nodes.jsonl`. One JSON line per node type, the short names,
inherited ones included. A run resumes after the last type
started and skips it. Run the script again until it prints `settable done`.
Runs under Python 2.7 (Maya 2018).
"""

from __future__ import print_function, unicode_literals

import io
import json
import os
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.cmds as cmds  # noqa: E402


def created_types(path):
    """The node types the creation dump made a node of."""
    found = []
    with io.open(path, encoding="ascii") as handle:
        for line in handle:
            entry = json.loads(line)
            plain = entry.get("plain")
            if plain is not None and "error" not in plain:
                found.append(entry["type"])
    return found


def left_out(node):
    settable = set(cmds.listAttr(node, settable=True, shortNames=True) or [])
    found = []
    for name in cmds.listAttr(node, shortNames=True) or []:
        if name not in settable:
            found.append(name)
    return found


version = cmds.about(version=True).split()[0]
nodes = os.path.join(sys.argv[1], "maya%s_nodes.jsonl" % version)
path = os.path.join(sys.argv[1], "maya%s_settable.jsonl" % version)
started = set()
if os.path.exists(path):
    with io.open(path, encoding="ascii") as handle:
        for line in handle:
            started.add(json.loads(line)["type"])
with io.open(path, "ab") as handle:
    for node_type in created_types(nodes):
        if node_type in started:
            continue
        handle.write(json.dumps({"type": node_type}).encode("ascii") + b"\n")
        handle.flush()
        entry = {"type": node_type}
        try:
            cmds.file(new=True, force=True)
            node = cmds.createNode(node_type)
            entry["unsettable"] = left_out(node)
            entry["arrays"] = cmds.listAttr(node, array=True, shortNames=True) or []
        except Exception as error:
            entry["error"] = "%s %s" % (type(error).__name__, str(error).strip())
        handle.write(json.dumps(entry, sort_keys=True).encode("ascii") + b"\n")
        handle.flush()
print("settable done")
maya.standalone.uninitialize()
