# py_maya_scene
`py_maya_scene` is a Python package for working with Autodesk Maya scene files (`.mb` and `.ma`) without Maya.

<center><strong><a href="https://Pouf.github.io/py-maya-scene/">Explore the docs »</a></strong></center>

Sibling project of [py-aep](https://github.com/forticheprod/py-aep), [py-premiere](https://github.com/Pouf/py-premiere) and [py-houdini](https://github.com/Pouf/py-houdini).

## About

Maya Binary files (`.mb`) are IFF chunk trees; Maya ASCII files (`.ma`) are MEL scripts. This package reads and writes both, keeping every byte it does not change, so that tools can inspect and edit scenes on machines and farms without a Maya licence.

## Status

Pre-alpha.

### Supported
Everything below works the same on `.mb` and `.ma` (Maya 2018 to 2025), through one scene model.

* Byte-identical round-trip: parse then save without edits gives the same bytes (all 771 production `.mb` and 3300 of 3305 production `.ma`; files that cannot be reproduced are refused at parse time); edits rewrite only the values they change, keeping Maya's own layout around them
* Scene model: version, file info, units, required plugins, references (at every depth, with file type), nodes (name, type, UUID, DAG paths including instances, stored attributes), connections
* Attribute values and flags (`node.attr("translate").value`, `.locked`, `.keyable`, `.channel_box`), read like `getAttr` in the scene's units and set in both formats: numbers, numeric compounds, multis, times, strings, arrays, component lists, matrices and reference edits. Checked against Maya 2022 and 2025's `getAttr` on 4800 attributes per file, and edits read back by Maya
* Listing and replacing external dependencies: references, every attribute Maya flags as a file name (textures, caches, audio, Arnold, Alembic...), attributes added with `addAttr -usedAsFilename`, plus Yeti and Golaem ones seen in production, and paths set on referenced nodes (reference edits). A reference moved to a `.ma` or `.mb` file gets the matching file type. Paths read as image sequences (`useFrameExtension`, in the file or by a reference edit) are flagged
* Reference edits: decoded and re-encoded byte for byte (parent, addAttr, setAttr, deleteAttr, connect/disconnectAttr, lock/unlock)
* Renaming nodes (`node.name = "new"`, `node.rename(...)`): parents, connections, relationships, instances, reference edits and the `externalContentTable` that name the node or its descendants are rewritten the way Maya writes them, and a transform's shapes follow like with `maya.cmds.rename`; checked against renames done by Maya 2018, 2022 and 2024. Optionally (`in_strings=True`) also node names in string attributes and in expression / script node MEL, which Maya leaves alone
* The `externalContentTable` follows remaps, renames and edited path values (CRC included)
* Putting every name and string through a function (`scene.replace_strings(fn)`), like a text replace over the whole file: node names, namespaces, reference nodes, the nodes named by connections and reference edits, string values, reference paths and `fileInfo`. Attribute names and Maya's default nodes are kept everywhere. Maya opens the result as the original with the names replaced, reference edits included
* Converting between `.mb` and `.ma` by saving to the other extension (`scene.save_as("asset.ma")`), record for record: nodes and their UUIDs, attribute values and flags, added attributes, aliases, connections, references and their edits, meshes, NURBS curves and surfaces, trimmed or not, lattices, component lists and skin weights. Nodes of third-party plugins convert once `py_maya_scene.add_node_types()` is given a dump of the plugin's node types, made in Maya by `scripts/mayapy/dump_schema.py`. Checked by opening converted fixtures, probe scenes and production library files in Maya and comparing every attribute and the geometry with the source
* Query commands like `maya.cmds` (`scene.cmds.ls(type="mesh")`, `listRelatives`, `listConnections`, `getAttr` through connections, `listAttr`, `attributeQuery`, `referenceQuery`, `sets`...), with Maya's names, flags and return values. Checked against the answers of Maya 2022 and 2025 on every fixture
* Edit commands like `maya.cmds` (`scene.cmds.setAttr`, `connectAttr`, `disconnectAttr`, `addAttr`, `deleteAttr`, `createNode`, `delete`, `parent`, `rename`, `lockNode`, `fileInfo`), with Maya's rules and errors. Checked against what Maya 2022 and 2025 do, and the saved files read back by both
* References loaded when a scene is parsed, as Maya does, their nodes listed and edited like the scene's own, and references made, loaded, unloaded, imported and removed (`scene.cmds.file(unloadReference="propRN")`), files imported (`scene.cmds.file(path, i=True)`), the edits saved as Maya's reference edits, and part of a scene exported to another file (`exportSelected`)
* Saving atomically: `save_as(path)` refuses to overwrite a file
* `maya-inspect`: chunk tree and chunk statistics of a `.mb` file

### Not supported (yet)
* Renaming default nodes
* Mesh geometry, NURBS, component lists and values Maya computes are converted but not given as attribute values
* Converting mesh values with holes and plugin data (Yeti)

## Installation

```sh
pip install py-maya-scene
```

For development:

```sh
uv sync --extra dev
```

## Getting started

```python
import py_maya_scene

scene = py_maya_scene.parse("shot.mb")
for dependency in scene.dependencies():
    print(dependency.node, dependency.attribute, dependency.path)

# Paths are passed exactly as stored; return None to keep one
scene.remap_paths(
    lambda path: path.replace("//server/old_project/", "//server/new_project/", 1)
    if path.startswith("//server/old_project/")
    else None
)
scene.save_as("shot_remapped.mb")

# Shapes, parents, connections, reference edits and the externalContentTable follow
scene = py_maya_scene.parse("asset.ma")
scene.node("box").name = "crate"
scene.save_as("asset_renamed.ma")
```

## Documentation

See the [documentation](https://Pouf.github.io/py-maya-scene/), and its [File Format](https://Pouf.github.io/py-maya-scene/file_format/) page for what is known of the `.mb` and `.ma` formats.
