# Known Limitations

This page documents limitations of py_maya_scene that arise from reading a
scene file rather than querying a running Maya.

## The file, not the loaded scene

py_maya_scene sees what the file stores. Referenced files are not loaded, so
the nodes they hold are not in `Scene.nodes`; only the reference itself and
the edits the file makes to referenced nodes are.

## Attribute values

`Node.attr()` gives the value and flags the file gives an attribute, which is
what `getAttr` gives for most attributes. Not always:

- An attribute driven by a connection or an animation curve gives its stored
  static value, not the evaluated one.
- These raise `NotImplementedError`:
  - outputs Maya computes and never stores (`worldMatrix`);
  - elements of the multis a node keeps itself, which the file leaves out
    unless it sets them (mesh vertices, animation key tangents);
  - mesh geometry (`vt`, `ed`, `fc`, `n`), and the colours of RGB and
    alpha-only colour sets, whose records hold 3 and 1 numbers per colour;
  - NURBS curves and surfaces, `Int64Array`, `matrixArray`, character
    mappings and generic compounds.
- An `xform` matrix reads as its parts (`Xform`), where `getAttr` gives the
  composed 16-value matrix.
- What py_maya_scene knows of an attribute (kind of value, unit, default,
  keyable state) comes from the schemas of Maya 2022 and 2025. A file of
  Maya 2024 or older reads with Maya 2022's, which covers 2018 and 2019 files
  only as far as their attributes did not change since. Plugin attributes the
  schemas do not know read as stored, with no unit conversion, and their
  keyable state comes from `.mb` records only.
- A multi lists the elements the file stores. Elements at their default can
  be left out, even when Maya counts them.

Setting an attribute writes into the records that hold it, or adds a record
of its own. Maya would sometimes write a parent attribute instead (`.t` for
`tx`), which reads the same. Numbers are written in their shortest exact
form, not always with Maya's digits. Writing back the value read changes
nothing. A locked or connected attribute is refused, as in Maya. So are a
multi with no element index, a range of elements (values and flags), and
numbers that are not finite, do not fit the attribute's kind, or pass a
built-in attribute's limits or enum fields (the limits of attributes a file
adds are not checked). An attribute added by a Maya newer than the file has
no spec, so it cannot be set. Keyable and
channel box are exclusive, as in Maya: turning one on turns the other off. `remap_paths` and `rename` rewrite
locked and connected attributes all the same.

`Node.attributes` lists what the file stores, which differs between formats
for the same scene. `.mb` keeps mesh geometry and some animation curve arrays
out of attribute records, where `.ma` writes `setAttr` statements.

## Commands

`Scene.cmds` answers `ls`, `objExists`, `nodeType`, `objectType`,
`listRelatives`, `listConnections`, `connectionInfo`, `isConnected`,
`getAttr`, `listAttr`, `attributeQuery`, `addAttr -query`, `referenceQuery`,
`sets -query`, `lockNode -query`, `xform -query`, `currentUnit -query`,
`currentTime -query`, `fileInfo -query`, `namespaceInfo` and the scene
name, type and references of `file -query` as Maya does for the same file
opened without loading its references. Each is checked against Maya 2022 and 2025
on every fixture. Not everything Maya knows is in a file:

- Maya's own default nodes (`time1`, `lambert1`, `initialShadingGroup`...) and
  the connections between them are listed for the Maya version that saved the
  file, known for Maya 2019 and 2022 to 2025. The default nodes a plugin
  adds when it loads (Arnold's `defaultArnoldRenderOptions`) are not.
- Referenced nodes are not listed, since references are not loaded.
- A wildcard does not find the nodes Maya hides from a plain `ls`, its object
  filters.
- `listConnections` and `connectionInfo` give the connections plug by plug in
  file order. Maya orders the connections of one plug its own way.
- A connection made with `-nextAvailable` takes the first free element. On
  `defaultShaderList1`, Maya takes one that depends on what the session did
  before.
- `getAttr` gives the value the file stores. A connected plug gives the
  value of the plug that drives it, through `unitConversion` nodes too,
  when that plug holds a stored value. An animation curve gives its value
  at the time the file was saved at where no key is interpolated, at a key
  or outside the keys of a curve that stays constant there. `getAttr`
  raises `NotImplementedError` when Maya computes the driving plug
  otherwise, as between the keys of a curve, for a constraint, an
  expression, a matrix of the hierarchy or the output of a shader.
- `getAttr` gives `None` for the data Maya's own `getAttr` shows nothing
  of, meshes, curves, surfaces, lattices, `Int64Array` and `matrixArray`.
  A compound or a multi with a child or an element that is not a number
  raises Maya's `RuntimeError`. The elements of a multi the node keeps
  itself, as animation keys, raise `NotImplementedError`, and so do the
  whole list of layer ids of a layer manager, a multi of numbers Maya
  computes that the file does not store, an output of no known kind, and
  a plug name several nodes with the attribute share, of which Maya gives
  each value.
- A plug that takes any data, as the member plugs of a set or the
  placeholders of a reference, shows what the plug driving it gives. For a
  member of a set that is an error, as in Maya once it has read the member.
  Right after a file opens Maya may give `None` instead.
- `attributeQuery` answers what Maya's node types declare, read from Maya
  2022 and 2025, and what the `addAttr` of the file holds. The flags, enum
  names and soft limits of a node type neither Maya has are not known. Maya
  2025 takes a name with its parents (`colorSet.representation`), each the
  parent of the next, Maya 2022 does not. Maya 2023 and 2024 were not
  checked and are taken to answer like Maya 2022.
- `listAttr` lists attributes in Maya's order for the node types of Maya 2022
  and 2025. Attributes of other node types come in schema order. The
  attributes a plugin adds to Maya's own node types, as Arnold does, are
  listed when the file requires the plugin.
- References answer as they do while not loaded. `referenceQuery -isLoaded`
  is false, `-nodes` gives nothing, `file -query -deferReference` is true and
  the references of a referenced file are not known. `-filename` expands
  environment variables and does not search for a missing file.
  `referenceQuery -namespace` fails as in Maya, since the namespace exists
  once the reference is loaded. `file -query -namespace` gives it.
- Edit strings show numbers the way Maya does, six decimals, or six digits
  below one. Maya shows another number for a whole number beyond 32 bits,
  py_maya_scene shows the stored one. Edits on the references of a
  referenced file are not listed, as in Maya while it is not loaded.
- `sets -query` lists members in file order, Maya orders them its own way,
  and so does `select` of a set.
- `getAttr` of the matrices of a transform and `xform` compute them as Maya
  does, up to the last bits of a number. A node placed by a connection Maya
  computes, as a constraint, raises `NotImplementedError`, and so does
  `xform -boundingBox` and `exactWorldBoundingBox`, which need the points
  of shapes.
- `listAttr -multi`, `-settable` and `-category`, `ls -visible` and
  `lockNode -lockName` are not handled. Maya lists for `-multi` the
  elements it made, which depends on what was asked before.
- `addAttr -query -exists` of an attribute of the node type is not handled.
- The commands that need the scene evaluated are not handled.

`Scene.cmds` also edits with `setAttr`, `rename`, `lockNode`, `fileInfo`,
`connectAttr`, `disconnectAttr`, `addAttr`, `deleteAttr`, `createNode`,
`delete`, `parent`, `select`, `sets`, `shadingNode`, `xform`, `move`,
`rotate` and `scale`.
After each edit the scene, the file it saves and the file it converts to
answer what Maya answers after the same edit, and Maya 2022 and 2025 read
the saved files back with those answers. What they refuse where Maya does
not, with `NotImplementedError`:

- `setAttr` on an animated plug. Maya keeps such a value only until it
  reads the curve again. Also on a number Maya computes, as the output of
  a curve, which Maya takes and computes again.
- `setAttr -type` for arrays and matrices. Numbers, compounds of numbers,
  strings and string arrays are set. Also `setAttr` on a plug of no known
  kind, an attribute of a plugin type whose dump is missing.
- `setAttr` on a default node the file does not name yet (`lambert1` in a
  file that never changed it).
- `lockNode` on a default node, since Maya does not save that lock, and its
  `lockName` and `lockUnpublished` flags.
- A number that does not fit its kind (40000 for a `short`) raises
  `RuntimeError`. Maya wraps it around.
- `connectAttr` from a compound to one number and from a message to a
  number, which Maya makes, and on a name several nodes have, of which Maya
  takes one.
- `connectAttr -force` over a connection Maya makes itself, and between
  compounds whose children are in different units.
- `disconnectAttr` when the destination would keep a value Maya computes,
  as the output of a constraint, or data with no setter, as a mesh, or
  what it was passed, as the input of a `unitConversion` node.
- `addAttr` on a default node the file does not name yet, and `addAttr
  -edit` of `hasMaxValue` and `hasSoftMinValue`, of the limits of what
  holds no number, of limits that cross, and of the default of a multi.
- `deleteAttr` of an attribute that holds a file name, and of one an
  animation curve or a `unitConversion` node is connected to, which Maya
  deletes with it.
- `createNode` of a node type Maya was not measured on, such as a plugin
  type or one Maya lacks, of which it makes an `unknown` node. Also under a
  shape or under an instanced node, its `skipNotify` flag, and a name that
  starts with `|` given with a parent, which Maya numbers.
- `delete` that takes along a constraint or the history of a shape, which
  leave values and a shape Maya computed, of a reference node, of an instanced node, of a node a reference edit names, and its
  flags (`constructionHistory`, `channels`...).
- `parent` of a node outside the DAG, which Maya takes for the members of
  a set, of an instanced node or of a node above one, after which Maya
  lists the instance by another path, of a node under a shape or under a
  shape, of a shape under its own transform, after which Maya moves the
  transform under another node given, and with `addObject`. Without
  `relative` under parents that move it, a joint, a node with pivots or a
  rotate axis, and a node whose translation, rotation, scale or shear a
  connection gives, are refused. Without `relative` under parents that move
  nothing, the node moves as with it.
- `select` of a pattern, which Maya also finds the hidden nodes for, and
  of an instanced node, which Maya selects by its path.
- `sets` of components and plugs, `sets -renderable` of members, and a set
  made with no name. A plugin shape given to a shading group.
- `rotate` and `scale` of a node whose parents turn or scale it, but a
  relative `rotate`. `move -objectSpace` of a node that turns or scales,
  `xform -worldSpace -scale`, and `xform` edits of pivots, shear and the
  bounding box. `xform -query` of a set or a pattern, which Maya takes the
  members of, and of a node whose world matrix has no scale on an axis.
- `addAttr -query` of a path below an attribute of the node type, which
  Maya answers for some and raises for others, and `addAttr` of a `byte`
  or `char` whose default falls out of 0 to 255, which Maya gives and then
  reads back as zero.
- `setAttr` of `renderLayerManager.currentRenderLayer`, which takes the
  number of a render layer only.
- `xform`, `move`, `rotate` and `scale` of a node whose translation,
  rotation, scale or shear an animation curve gives, which Maya sets until
  it reads the curve again, as `setAttr`. `addAttr -edit -hasMinValue
  true` and `-hasMaxValue true`, of `-category` on an attribute that has
  some, and of `-indexMatters`. `parent` of a node named alone under
  itself as the node selected last.

`getAttr` of a plug that takes any data, as a shading group's
`surfaceShader`, gives `None` once it is disconnected. Maya keeps what it
was passed until the file is read again, the plug is not stored.
- `connectAttr` of a number to a compound of numbers in another unit,
  which Maya connects through a conversion node.

Some node types refuse connections by rules of their own, as Alembic's
cache node refuses its own `nodeState`. `connectAttr` makes those
connections.

## Dependencies

- Paths are reported as stored: unresolved, with environment variables kept.
- File attributes come from Maya's own schema (attributes flagged as file
  names) and from the attributes a file adds with `addAttr -usedAsFilename`,
  plus Yeti and Golaem ones. Other plugin attributes holding paths need
  `extra` (see `Scene.dependencies`).
- For reference edits, the edited node's type is not stored in the file, so
  attributes are matched by name only.
- Text the file cannot store is refused before anything is written, by
  setters and by `remap_paths`: a NUL anywhere, an empty reference path,
  characters the code page lacks in any `.ma` string and in `.mb` reference
  and file paths. Other `.mb` strings are UTF-8 and take any character.

## Renaming

- Reference nodes and default nodes cannot be renamed.
- Node names inside the MEL of expressions and script nodes are only
  rewritten on request (`in_strings=True`), and a string that only looks like
  a node name is rewritten too.

## replace_strings

A node name the replace would make illegal (empty, a space, a leading digit)
is refused before anything is written, since Maya drops such nodes with their
children and connections. A `.ma` file also refuses a string its code page
cannot hold, and a reference edit word it writes without quotes that would no
longer read as one word.

## Files that are refused

A file that py_maya_scene cannot write back byte for byte is refused at parse
time (`ValueError`) rather than silently rewritten. So is a reference edit of
a kind not known yet. Damaged values parsing does not reach, such as a string
statement with no value, an attribute record cut short or a count that
disagrees with the values after it, raise `ValueError` when they are read or
converted.

## Converting

Saving to the other format gives the same scene to Maya, not Maya's own bytes.

- Refused with `NotImplementedError`:
  - mesh values (`-type "mesh"`) with holes in a `.ma`, since Maya reads
    their loops as faces, and in files of Maya 2019 and earlier, mesh
    values their grammar cannot hold (several UV sets, colours, normals,
    creases, pins, holes, component tags);
  - plugin node types a `.ma` file names, whose type ids it does not hold,
    unless `py_maya_scene.add_node_types()` was given a dump of their plugin;
  - plugin data types, such as Yeti's, but for empty values Maya leaves out
    itself;
  - `.ma` statements and flags Maya does not write.
- Refused with `ValueError`:
  - numbers of an attribute no schema knows, such as those of plugin nodes
    with no dump added, unless they are 0, since their unit is not known;
  - text code page 1252 cannot hold, in a `.ma`;
  - mesh values with holes, in a `.ma` of Maya 2022 or later, since Maya
    reads one loop per face;
  - `Int64Array` numbers whose low half has its top bit set and whose high
    half is not all ones, since Maya reads the low half of a `.ma` as signed,
    and `.ma` halves in odd counts or beyond 32 bits;
  - trimmed NURBS surfaces held by any attribute but the `cc` of a
    `nurbsSurface` node, whose trims Maya's own `.ma` loses.
- Written differently from Maya, read the same by Maya 2022 and 2025:
  - numbers in their shortest exact form;
  - component lists grouped as `.ma` lists them;
  - bit `0x20` set on every `.mb` record;
  - a mesh's geometry chunk named `ci` whenever the mesh has `pt` tweaks.
- Lost as in Maya's own conversion: `vtxFace` component lists in `.ma`, pinned
  UVs of a UV set that follows a set without pins, the colours of
  alpha-only colour sets, the colour set representation of mesh values, and
  whether a mesh's geometry holds its component tags (`.ma` gives them as
  `gtag` records only, and both Maya and `.ma` > `.mb` put them in the
  geometry).

## Maya versions

Maya 2018 to 2025 (`FOR8` files).

## Not available yet

- `sets` that adds or removes components
