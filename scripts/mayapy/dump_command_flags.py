# -*- coding: utf-8 -*-
"""Export the flags of Maya commands as JSON, from the text of `help`.

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_command_flags.py build/schema

Writes `maya<version>_commands.json`, which `scripts/gen_command_flags.py`
reads. Runs under Python 2.7 (Maya 2018).
"""

from __future__ import print_function, unicode_literals

import io
import json
import os
import re
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.cmds as cmds  # noqa: E402

COMMANDS = [
    "addAttr",
    "attributeQuery",
    "connectAttr",
    "connectionInfo",
    "createNode",
    "currentUnit",
    "delete",
    "deleteAttr",
    "disconnectAttr",
    "file",
    "fileInfo",
    "getAttr",
    "isConnected",
    "listAttr",
    "listConnections",
    "listRelatives",
    "lockNode",
    "ls",
    "namespaceInfo",
    "nodeType",
    "objExists",
    "objectType",
    "parent",
    "referenceQuery",
    "rename",
    "setAttr",
    "sets",
]
# `  -typ -type  String (multi-use)`, the argument types and notes are optional
FLAG = re.compile(r"^\s*-(\w+)\s+-(\w+)\s*(.*)$")


def flags(command):
    """Short name, long name, argument types and whether a flag can repeat."""
    found = []
    for line in cmds.help(command).splitlines():
        match = FLAG.match(line)
        if match is None:
            continue
        short, long_name, rest = match.groups()
        multi = "(multi-use)" in rest
        arguments = re.sub(r"\(.*?\)", "", rest).split()
        found.append([short, long_name, arguments, multi])
    return found


version = cmds.about(version=True)
data = {"maya": version, "commands": {c: flags(c) for c in COMMANDS}}
path = os.path.join(sys.argv[1], "maya" + version + "_commands.json")
with io.open(path, "wb") as f:
    f.write(json.dumps(data, indent=1, sort_keys=True).encode("ascii"))
print("wrote", path)
maya.standalone.uninitialize()
