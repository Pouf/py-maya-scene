# -*- coding: utf-8 -*-
"""Record what `createNode` makes of each node type and when Maya deletes a
node with its neighbours (`maya<version>_nodes.jsonl`).

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_node_creation.py build/schema

One JSON line per node type, written as they come. Creating or deleting some
node types crashes Maya, so a run resumes after the last type started and
skips it. Run the script again until it prints `node creation done`.

A node type is tried in a new scene each time. `plain` is what `createNode`
returns and makes, with the connections Maya makes along, `named` and
`parented` the same with a name and with a parent. The other entries tell
whether the node outlives a neighbour that is deleted, True when it does:
`without_out` with one destination and no source, `without_in` with one
source and no destination, `two_sources` and `two_destinations` with one of
the two left, `source_gone` and `destination_gone` with a source and a
destination. `deleted` lists what is left once the node itself is deleted.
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


def new():
    cmds.file(new=True, force=True)
    return set(cmds.ls(long=True))


def made(before):
    found = []
    for name in cmds.ls(long=True):
        if name not in before:
            found.append([name, cmds.nodeType(name)])
    return found


def wires(nodes):
    found = set()
    for name, _ in nodes:
        for source in (True, False):
            pairs = cmds.listConnections(
                name,
                plugs=True,
                connections=True,
                source=source,
                destination=not source,
            )
            pairs = pairs or []
            for i in range(0, len(pairs), 2):
                if source:
                    found.add((pairs[i + 1], pairs[i]))
                else:
                    found.add((pairs[i], pairs[i + 1]))
    return sorted(found)


def attempt(entry, key, call, *args):
    try:
        entry[key] = call(*args)
    except Exception as error:
        text = "%s %s" % (type(error).__name__, str(error).strip())
        entry[key] = {"error": text}


def plain(node_type):
    before = new()
    name = cmds.createNode(node_type)
    nodes = made(before)
    found = {"name": name, "nodes": nodes, "wires": wires(nodes)}
    found["again"] = cmds.createNode(node_type)
    return found


def named(node_type):
    before = new()
    name = cmds.createNode(node_type, name="probe")
    return {"name": name, "nodes": made(before)}


def parented(node_type):
    new()
    cmds.createNode("transform", name="grp")
    before = set(cmds.ls(long=True))
    name = cmds.createNode(node_type, name="probe", parent="grp")
    return {"name": name, "nodes": made(before)}


def holders():
    cmds.file(new=True, force=True)
    for holder in ("h1", "h2"):
        cmds.createNode("transform", name=holder)
        cmds.addAttr(holder, longName="link", attributeType="message")


def probe(node_type, sources, destinations):
    """A node of the type between the holders named."""
    holders()
    node = cmds.createNode(node_type, name="probe")
    for index, holder in enumerate(sources):
        name = "probeIn%d" % index
        cmds.addAttr(node, longName=name, attributeType="message")
        cmds.connectAttr(holder + ".message", node + "." + name)
    for holder in destinations:
        cmds.connectAttr(node + ".message", holder + ".link")
    return node


def outlives(node_type, sources, destinations, victim):
    node = probe(node_type, sources, destinations)
    cmds.delete(victim)
    return cmds.objExists(node)


def deleted(node_type):
    before = new()
    node = cmds.createNode(node_type, name="probe")
    cmds.delete(node)
    return [name for name, _ in made(before)]


TESTS = (
    ("without_out", (), ("h1",), "h1"),
    ("without_in", ("h1",), (), "h1"),
    ("two_sources", ("h1", "h2"), (), "h1"),
    ("two_destinations", (), ("h1", "h2"), "h1"),
    ("source_gone", ("h1",), ("h2",), "h1"),
    ("destination_gone", ("h1",), ("h2",), "h2"),
)

version = cmds.about(version=True).split()[0]
path = os.path.join(sys.argv[1], "maya%s_nodes.jsonl" % version)
started = set()
if os.path.exists(path):
    with io.open(path, encoding="ascii") as handle:
        for line in handle:
            started.add(json.loads(line)["type"])
with io.open(path, "ab") as handle:
    for node_type in sorted(cmds.allNodeTypes()):
        if node_type in started:
            continue
        handle.write(json.dumps({"type": node_type}).encode("ascii") + b"\n")
        handle.flush()
        entry = {"type": node_type}
        attempt(entry, "plain", plain, node_type)
        if "error" not in entry["plain"]:
            attempt(entry, "named", named, node_type)
            attempt(entry, "parented", parented, node_type)
            attempt(entry, "deleted", deleted, node_type)
            for key, sources, destinations, victim in TESTS:
                attempt(entry, key, outlives, node_type, sources, destinations, victim)
        text = json.dumps(entry, sort_keys=True)
        handle.write(text.encode("ascii") + b"\n")
        handle.flush()
print("node creation done")
maya.standalone.uninitialize()
