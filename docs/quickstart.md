# Quick Start

## Parse a scene

```python
import py_maya_scene

scene = py_maya_scene.parse("shot.mb")  # or a .ma file

print(f"Maya version: {scene.version}")
print(f"File info: {scene.file_info}")
for plugin in scene.plugins:
    print(f"Requires {plugin.name} {plugin.version}")
```

The format is told apart by content, not by extension.

## Iterate over nodes and attributes

```python
for node in scene.nodes:
    print(f"{node.path} ({node.type})")

node = scene.node("diffuseTex")  # a unique short name, or a DAG path
for attribute in node.attributes:  # the attributes the file stores
    print(f"  {attribute.name} = {attribute.value!r}")
print(node.attr("fileTextureName").value)  # a short or long name
```

## Read and set values

An attribute reads every record that sets it, like `getAttr`, in the scene's
units:

```python
print(scene.units)  # Units(linear='cm', angle='deg', time='film')
transform = scene.node("box")
print(transform.attr("translate").value)  # (0.0, 2.5, 0.0)
print(transform.attr("tx").locked, transform.attr("tx").keyable)

transform.attr("rotateY").value = 45  # degrees, if the scene is in degrees
transform.attr("translate").locked = True
scene.save_as("box_edited.mb")
```

Values the file does not store read as the attribute's default. An
attribute driven by a connection or an animation curve gives its stored
static value, and setting a locked or connected attribute raises
`ValueError`, as in Maya.

## Ask like maya.cmds

`scene.cmds` answers query commands of `maya.cmds` from the file, with the
same arguments, flags by long or short name, and return values:

```python
cmds = scene.cmds
for mesh in cmds.ls(type="mesh", long=True):
    print(mesh, cmds.listRelatives(mesh, parent=True, fullPath=True))
print(cmds.listConnections("box.translateX", plugs=True))
print(cmds.nodeType("boxShape", inherited=True))
```

It edits too, with Maya's rules and errors:

```python
cmds.setAttr("box.translate", 1, 2, 3)
cmds.setAttr("box.notes", "checked", type="string")
cmds.setAttr("box.translateX", lock=True)
print(cmds.rename("box", "crate"))  # crate, or crate1 when a sibling has the name
cmds.addAttr("crate", longName="weight", attributeType="double", keyable=True)
cmds.createNode("transform", name="lid", parent="crate")
cmds.parent("lid", world=True, relative=True)
cmds.connectAttr("crate.translateX", "lid.translateX")
cmds.disconnectAttr("crate.translateX", "lid.translateX")
cmds.delete("lid")
cmds.lockNode("crate")
cmds.fileInfo("status", "approved")
scene.save_as("edited.ma")
```

Names come back as Maya gives them, the shortest that names one node
(`grp|box` when two nodes are named `box`), and a command gives `None`
where Maya does. A flag Maya has and py_maya_scene does not handle yet raises
`NotImplementedError`. What a file cannot answer is listed in
[Known Limitations](limitations.md).

## Inspect references

```python
for reference in scene.references:
    print(f"{reference.node}: {reference.path} ({reference.file_type})")
    print(f"  namespace: {reference.namespace}, deferred: {reference.deferred}")

# References made by referenced files, as recorded in this file
for reference in scene.nested_references:
    print(f"depth {reference.depth}: {reference.path}")
```

`parse()` loads the references Maya loads when it opens the scene. Their nodes
are in `scene.nodes` with the scene's own:

```python
own = [node for node in scene.nodes if not node.is_referenced]
```

A reference whose file is missing stays unloaded, with a warning in the log.
To read the one file and nothing else, which is faster and enough to list or
remap paths:

```python
scene = py_maya_scene.parse("shot.mb", load_references=False)
```

What is done to a referenced node is saved as a reference edit. `scene.cmds`
also loads, unloads and makes references:

```python
cmds = scene.cmds
cmds.setAttr("prop:root.translateX", 5)
cmds.file(loadReference="deferredRN")
print(cmds.referenceQuery("propRN", editStrings=True))
cmds.file("assets/lamp.ma", reference=True, namespace="lamp")
scene.save_as("edited.ma")
```

Loading is no edit. A scene saved with nothing changed keeps the bytes of its
file.

## Export part of a scene

`file -exportSelected` writes the selected nodes with what they need, such as
their shading groups and their animation curves:

```python
cmds = scene.cmds
cmds.select("lamp")
cmds.file("lamp.ma", exportSelected=True, type="mayaAscii", force=True)
```

## List file dependencies

`dependencies()` lists every file path the scene stores: references at every
depth, the attributes Maya flags as file names (textures, caches, audio,
Alembic...) and paths set on referenced nodes by reference edits.

```python
for dependency in scene.dependencies():
    print(
        f"{dependency.kind}: {dependency.node}.{dependency.attribute} = {dependency.path}"
    )
```

Attributes Maya's schema does not flag can be added per node type:

```python
scene.dependencies(extra={"transform": ["icon_path"]})
```

## Remap paths

`remap_paths()` covers everything `dependencies()` lists. The function sees
each path exactly as stored and returns the new path, or `None` to keep it.

```python
def remap(path):
    if path.startswith("//server/old_project/"):
        return path.replace("//server/old_project/", "//server/new_project/", 1)
    return None


changed = scene.remap_paths(remap)
print(f"{changed} paths changed")
```

A reference moved to a `.ma` or `.mb` file gets the matching file type.

## Rename a node

Parents, connections, relationships, instances, reference edits and the
`externalContentTable` that name the node are rewritten the way Maya writes
them. Like `maya.cmds.rename`, a transform's shapes follow.

```python
scene.node("box").name = "crate"

# Keep the shapes' names, and also rewrite node names in string attributes
# and in expression / script node MEL (which Maya leaves alone)
scene.node("ball").rename("sphere", shapes=False, in_strings=True)
```

## Replace strings everywhere

`replace_strings()` puts every name and string the file stores through one
function, like a text replace over the whole file: node names, namespaces,
reference nodes, string values, reference paths and `fileInfo`.

```python
scene = py_maya_scene.parse("asset.mb")
scene.replace_strings(lambda text: text.replace("old_asset", "new_asset"))
```

## Save

```python
scene.save_as("shot_edited.mb")  # refuses to overwrite an existing file
```

Nothing overwrites a file. Rename or delete the old one first.

The format stays the one of the scene's file, unless the name has the other
format's extension.

## Convert

```python
scene = py_maya_scene.parse("asset.mb")
scene.save_as("asset.ma")
```

Saving to the other extension, `.ma` or `.mb`, converts the scene. The last
of these extensions in the name counts, so `asset.ma.bak` converts too.
`scene.path` is then `asset.ma`. What conversion refuses is listed in
[Known Limitations](limitations.md).

A `.ma` file names the node types of a plugin but not their type ids, and
neither format says what kind of number their attributes hold. For plugins
Maya does not ship, dump their node types once, from a Maya where they load:

```sh
mayapy scripts/mayapy/dump_schema.py build/schema myDeformer myNodes
```

then add the dump before converting:

```python
py_maya_scene.add_node_types("build/schema/maya2022_plugins.json")
py_maya_scene.parse("rig.ma").save_as("rig.mb")
```

The added types also give attribute values, file path attributes and
long attribute names for the nodes of these plugins.
