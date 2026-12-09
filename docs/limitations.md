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
  - NURBS curves and surfaces, component lists, character mappings and
    generic compounds.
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

- A `maya.cmds`-like API on a scene file, beyond attribute values and flags
- Adding or removing attributes and connections
