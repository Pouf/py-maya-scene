# -*- coding: utf-8 -*-
"""Export what Maya loads when it opens a scene, as `<scene>.loaded.json`.

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_loaded.py samples/models/maya2025

Every scene of the folder that references a file is opened as Maya opens it by
default, in both formats. Runs under Python 2.7 (Maya 2018).
"""

from __future__ import print_function, unicode_literals

import glob
import io
import json
import os
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.cmds as cmds  # noqa: E402


def opened(path):
    # A plugin an earlier file loaded adds its default nodes to this one
    cmds.file(new=True, force=True)
    for plugin in cmds.pluginInfo(query=True, listPlugins=True) or []:
        if plugin not in STARTUP_PLUGINS:
            cmds.unloadPlugin(plugin, force=True)
    cmds.file(path, open=True, force=True)
    nodes = cmds.ls(type="reference")
    references = {}
    for node in nodes:
        if node != "sharedReferenceNode":
            references[node] = cmds.referenceQuery(node, isLoaded=True)
    return {
        "references": references,
        "ls": cmds.ls(),
        "dag": cmds.ls(long=True, dagObjects=True),
    }


STARTUP_PLUGINS = set(cmds.pluginInfo(query=True, listPlugins=True) or [])
folder = os.path.abspath(sys.argv[1]).replace("\\", "/")
os.environ["PY_MAYA_SAMPLES"] = folder
for path in sorted(glob.glob(folder + "/*.ma")):
    with io.open(path, encoding="latin-1") as f:
        if "\nfile -r" not in f.read():
            continue
    base = os.path.splitext(path)[0]
    data = {"ma": opened(base + ".ma"), "mb": opened(base + ".mb")}
    # ASCII JSON in binary mode: the same bytes from Python 2.7 (Maya 2018) and 3
    with io.open(base + ".loaded.json", "wb") as f:
        f.write(json.dumps(data, indent=1, sort_keys=True).encode("ascii"))
    print("wrote", base + ".loaded.json")
maya.standalone.uninitialize()
