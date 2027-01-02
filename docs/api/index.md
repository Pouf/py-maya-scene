# API Reference

Welcome to the py_maya_scene API reference. This section provides detailed documentation for the classes and functions of the library.

## Main Entry Point

The primary function you'll use is [`parse()`](parsers.md).

## Core Modules

### [Scene](scene.md)

The `Scene` parsed from a `.mb` or `.ma` file: version, plugins, references, nodes, connections, dependencies, remapping and saving.


### Nodes

What the file creates or edits:

- [Node](node.md) - A node, with its name, type, UUID and DAG paths
- [Attribute](attribute.md) - The value and flags of one attribute, like `getAttr`, in the scene's units
- [Attribute Spec](other/attribute_spec.md) - What is known of an attribute: kind of value, default, limits and flags
- [Xform](other/xform.md) - The parts of an `xform` matrix value

### References

Links to other scene files:

- [Reference](reference.md) - A reference, at any depth
- [Reference Edits](other/reference_edits.md) - The edits a file makes to referenced nodes

### [Commands](commands.md)

`Scene.cmds`, the query and edit commands of `maya.cmds` on the file, with Maya's names, flags, return values and errors.

### Other

Values returned by the scene:

- [Units](other/units.md) - The linear, angle and time units of the scene
- [Dependency](other/dependency.md) - A file path the scene stores
- [Connection](other/connection.md) - A `connectAttr` stored in the file
- [Plugin](other/plugin.md) - A required plugin

## Quick Start

See the [Quick Start guide](../quickstart.md) for usage examples (parsing, dependencies, remapping, renaming, saving).
