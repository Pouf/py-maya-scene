# -*- coding: utf-8 -*-
"""Dump what `dump_schema.py` does not hold of node types and their attributes.

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" scripts/mayapy/dump_type_details.py build/schema

Writes `maya<version>_details.json` next to the `maya<version>.json` of
`dump_schema.py`, which sorts the attributes of a type by name.

- `types` gives for each node type the short names of its attributes,
  inherited ones included, in the order its class lists them.
- `plugins` gives for each plugin that dump loaded the attributes it adds to
  the node types Maya had before it, those of the plugins loaded earlier
  included. A plugin that loads another one gets the attributes of both.
- `details` gives for each node type, by short name of the attributes it
  declares, what `attributeQuery` answers: `t` the attribute type, `f` one
  letter per flag that is not the usual one (`h` hidden, `r` not readable,
  `w` not writable, `c` not connectable, `u` used as color, `s` a multi
  with one element per instance of the node, `i` a multi whose indices do
  not matter, `d` a plug whose element goes once disconnected, `z` one that
  goes back to its default then), `e` the enum
  names, `smn` and `smx` the soft limits in centimetres, radians and seconds.
  `gen_type_details.py` adds the letter `n` for an attribute `listAttr
  -settable` leaves out, from `dump_settable.py`.
"""

from __future__ import print_function, unicode_literals

import io
import json
import os
import sys

import maya.standalone

maya.standalone.initialize(name="python")
import maya.api.OpenMaya as om  # noqa: E402
import maya.cmds as cmds  # noqa: E402

# Types whose node is created to compare what the classes say with the commands
CHECKED = ["transform", "mesh", "lambert", "file", "animCurveTL"]
# `attributeQuery` flag, the answer that gets a letter, the letter
FLAGS = [
    ("hidden", True, "h"),
    ("readable", False, "r"),
    ("writable", False, "w"),
    ("connectable", False, "c"),
    ("usedAsColor", True, "u"),
]


def type_names():
    names = []
    for entry in cmds.allNodeTypes(includeAbstract=True):
        names.append(entry.split(" ")[0])
    return names


def class_attributes(name):
    """The attributes of a node type, None for a type with no class."""
    try:
        return list(om.MNodeClass(name).getAttributes())
    except (RuntimeError, ValueError):
        return None


def attributes(name):
    """Short names of the attributes of a node type, None for a type with no class."""
    found = class_attributes(name)
    if found is None:
        return None
    return [om.MFnAttribute(obj).shortName for obj in found]


def all_attributes():
    types = {}
    for name in type_names():
        names = attributes(name)
        if names is not None:
            types[name] = names
    return types


def added_by_plugins(plugins, types):
    """What each plugin adds to the types Maya had before it."""
    added = {}
    for plugin in plugins:
        try:
            cmds.loadPlugin(plugin, quiet=True)
        except RuntimeError:  # not installed for this Maya version
            continue
        changed = {}
        for name, known in types.items():
            if om.MNodeClass(name).attributeCount == len(known):
                continue
            now = attributes(name)
            before = set(known)
            changed[name] = [short for short in now if short not in before]
            types[name] = now
        if changed:
            added[plugin] = changed
        print(plugin, len(changed), "types changed")
        # The types of the plugin, which a later plugin may add attributes to
        for name in type_names():
            if name not in types:
                names = attributes(name)
                if names is not None:
                    types[name] = names
    return added


def flag_letters(obj):
    fn = om.MFnAttribute(obj)
    states = {
        "hidden": fn.hidden,
        "readable": fn.readable,
        "writable": fn.writable,
        "connectable": fn.connectable,
        "usedAsColor": fn.usedAsColor,
    }
    letters = ""
    for flag, marked, letter in FLAGS:
        if states[flag] == marked:
            letters += letter
    return letters


def soft_limits(obj):
    """Whether the attribute has a soft minimum and a soft maximum."""
    if obj.hasFn(om.MFn.kNumericAttribute):
        fn = om.MFnNumericAttribute(obj)
    elif obj.hasFn(om.MFn.kUnitAttribute):
        fn = om.MFnUnitAttribute(obj)
    else:
        return False, False
    try:
        return fn.hasSoftMin(), fn.hasSoftMax()
    except RuntimeError:  # a few attributes of plugin types have no limits to ask
        return False, False


def attribute_details(node_type, obj):
    short = om.MFnAttribute(obj).shortName
    out = {}
    try:
        out["t"] = cmds.attributeQuery(short, type=node_type, attributeType=True)
    except RuntimeError as error:
        out["error"] = str(error).strip()
        return out
    letters = flag_letters(obj)
    fn = om.MFnAttribute(obj)
    if fn.worldSpace:
        letters += "s"
    if fn.array and not fn.indexMatters:
        letters += "i"
    if fn.disconnectBehavior == om.MFnAttribute.kDelete:
        letters += "d"
    elif fn.disconnectBehavior == om.MFnAttribute.kReset:
        letters += "z"
    if letters:
        out["f"] = letters
    if out["t"] == "enum":
        names = cmds.attributeQuery(short, type=node_type, listEnum=True)
        if names:
            out["e"] = names[0]
    soft_minimum, soft_maximum = soft_limits(obj)
    if soft_minimum:
        out["smn"] = cmds.attributeQuery(short, type=node_type, softMin=True)[0]
    if soft_maximum:
        out["smx"] = cmds.attributeQuery(short, type=node_type, softMax=True)[0]
    return out


def nearest_parent(name, types):
    try:
        inherited = cmds.nodeType(name, inherited=True, isTypeName=True) or []
    except RuntimeError:
        return None
    for parent in reversed(inherited[:-1]):
        if parent in types:
            return parent
    return None


def all_details(types):
    """The details of the attributes each type declares itself."""
    details = {}
    for name in sorted(types):
        parent = nearest_parent(name, types)
        inherited = set(types[parent]) if parent else set()
        found = {}
        for obj in class_attributes(name) or []:
            short = om.MFnAttribute(obj).shortName
            if short not in inherited:
                found[short] = attribute_details(name, obj)
        details[name] = found
    return details


def check_order(types):
    for name in CHECKED:
        cmds.file(new=True, force=True)
        node = cmds.createNode(name)
        listed = cmds.listAttr(node, shortNames=True)
        last = [short.split(".")[-1] for short in listed]
        same = sorted(last) == sorted(types[name])
        print("attributes of", name, "same as listAttr" if same else "DIFFER")


def check_flags():
    """Whether the classes and `attributeQuery` on a node give the same flags."""
    for name in CHECKED:
        cmds.file(new=True, force=True)
        node = cmds.createNode(name)
        different = 0
        for obj in class_attributes(name):
            short = om.MFnAttribute(obj).shortName
            letters = ""
            for flag, marked, letter in FLAGS:
                if cmds.attributeQuery(short, node=node, **{flag: True}) == marked:
                    letters += letter
            if letters != flag_letters(obj):
                different += 1
                print("   ", name, short, repr(letters), repr(flag_letters(obj)))
        print("flags of", name, "same as attributeQuery" if not different else "DIFFER")


out_dir = sys.argv[1] if len(sys.argv) > 1 else "build/schema"
version = cmds.about(version=True).split()[0]
with io.open(os.path.join(out_dir, "maya%s.json" % version), "rb") as f:
    plugins = json.loads(f.read().decode("ascii"))["plugins"]
bare = all_attributes()
check_order(bare)
check_flags()
added = added_by_plugins(plugins, bare)
types = all_attributes()
# Limits come in the units of the scene, these are the units files store
cmds.currentUnit(linear="cm", angle="rad", time="sec")
details = all_details(types)
path = os.path.join(out_dir, "maya%s_details.json" % version)
# ASCII JSON in binary mode, as `dump_schema.py` writes it
with io.open(path, "wb") as f:
    f.write(
        json.dumps(
            {
                "maya": cmds.about(version=True),
                "plugins": added,
                "types": types,
                "details": details,
            },
            indent=0,
            sort_keys=True,
        ).encode("ascii")
    )
print("wrote", path, len(types), "types")
maya.standalone.uninitialize()
