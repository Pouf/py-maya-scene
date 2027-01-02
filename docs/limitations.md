# Known Limitations

This page documents limitations of py_maya_scene that arise from reading a
scene file rather than querying a running Maya.

## The file and its references

py_maya_scene sees what files store. `parse()` loads the references Maya loads
when it opens the scene, so `Scene.nodes` holds their nodes too, and
`node.is_referenced` tells them from the scene's own.

- A reference stays not loaded, with a warning in the log, when its file is
  missing, is not a `.ma` or a `.mb` file (Alembic, USD), leads back to
  itself, or is refused for another reason listed [below](#references). The
  scene keeps the reference as it was, where Maya defers one it did not find.
- Loading reads every referenced file, which can take 10 seconds on a shot
  with several rigs. `parse(path, load_references=False)` reads the one file,
  which is enough to list and remap its dependencies.
- `Scene.reference_edits()` gives the edits of loaded references to read
  only. Changing them takes a scene parsed with `load_references=False`.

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

`Scene.cmds` answers the commands and flags listed in
[Commands](api/commands.md) as Maya does for the same file opened with its
references loaded or not. Each is checked against Maya 2022 and 2025. Not
everything Maya knows is in a file:

- Maya's own default nodes (`time1`, `lambert1`, `initialShadingGroup`...) and
  the connections between them are listed for the Maya version that saved the
  file, known for Maya 2019 and 2022 to 2025. The default nodes a plugin
  adds when it loads (Arnold's `defaultArnoldRenderOptions`) are not.
- The nodes and the namespace of a reference that is not loaded are not
  listed.
- A wildcard does not find the nodes Maya hides from a plain `ls`, its object
  filters, neither in `ls` nor in `select` or any other command.
- `listConnections` and `connectionInfo` list the connections as Maya does
  for a file just opened, but for `-skipConversionNodes` and the plugs of
  `defaultColorMgtGlobals`, in an order of their own in Maya. After edits the
  order can differ, in animation layers, deformers put in front of others,
  united meshes and references.
- `getAttr` gives the value the file stores. A connected plug gives the
  value of the plug that drives it, through `unitConversion`, `pairBlend`
  and `blendWeighted` nodes too, or what an animation curve, a constraint,
  an animation layer, an expression or a utility node gives (listed in
  `docs/file_format.md`). `getAttr` raises `NotImplementedError` when Maya
  computes the driving plug otherwise, as the output of a shader, and for
  `angleBetween` of opposite vectors and the inverse of a matrix with no scale
  on an axis.
- The expressions evaluated are those of numbers and vectors, with `if`,
  loops and variables. One with a string, an array, a `switch`, a command, or
  a call to `noise`, `rand` or `gauss` is refused. So is an output the
  expression does not set or fails to give, as after a division by zero, which
  Maya leaves at what the session gave it last, and an expression that reads
  what it gave last or a variable not set.
- `getAttr` gives `None` for the data Maya's own `getAttr` shows nothing
  of, meshes, curves, surfaces, lattices, `Int64Array` and `matrixArray`.
  A compound or a multi with a child or an element that is not a number
  raises Maya's `RuntimeError`. The elements of a multi the node keeps
  itself, as animation keys, raise `NotImplementedError`, and so do the
  whole list of layer ids of a layer manager, a multi of numbers Maya
  computes that the file does not store, an output of no known kind, and
  several plugs at once of a kind Maya was not measured on, as colours.
  `setAttr -type` of several elements at once (`x[0:3]`) is refused.
- Reading an element a multi of a node type lacks makes it in Maya's session,
  so `getAttr -multiIndices` lists it afterwards. Here a query makes nothing.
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
- Edit strings show numbers the way Maya does, six decimals, or six digits
  below one. Maya shows another number for a whole number beyond 32 bits,
  py_maya_scene shows the stored one.
- `sets -query` lists members in file order, Maya orders them its own way,
  and so does `select` of a set.
- `getAttr` of the matrices of a transform and `xform` compute them as Maya
  does, up to the last bits of a number. A node placed by a plug whose value
  `getAttr` refuses raises `NotImplementedError` too.
- Animation curves are evaluated as Maya evaluates them, through a port
  of AnimX. Quaternion rotation curves, a curve of time whose input comes
  from a connection, as a time warp, and tangent types Maya no longer
  makes raise `NotImplementedError`. `keyframe` and `keyTangent` take a
  curve, a plug or a node one curve drives, `keyframe -eval` one time, not of
  a driven key.
- After `setKeyframe`, Maya goes on giving the value the plug had until
  something else makes it compute the plug again, as `currentTime` or the
  matrix of the node. A key set meanwhile with no value takes it too.
  py_maya_scene gives the value of the curve at once.
- `setKeyframe` refuses a translate or a rotate next to one an animation
  layer or a `blendWeighted` drives, and a node named alone with a keyable
  multi, whose elements Maya's session holds. `cutKey` refuses the
  `-option` values that move the keys after the range (`curveCollapse`,
  `curveConnect`, `areaCollapse`), and `-option curve` where it would put a
  key on a weighted curve. `keyTangent` refuses the angle of a stepped
  tangent. `keyframe` refuses keys moved past others with `-option over`,
  and later keys of a curve moved with no `-timeChange` or `-valueChange`,
  which Maya puts next to the first ones. A key command refuses vertices
  whose tweaks are connected.
  `keyTangent -global` refuses `weightedTangents`. After some edits Maya
  leaves a plateau tangent flat until something changes its key again,
  py_maya_scene gives the slope the keys have. A `playbackOptions` value the
  file does not set raises, Maya then answers from its preferences.
- The keys `selectKey` picks and those `copyKey` and `cutKey` keep last as
  long as the scene is open, as in Maya. `pasteKey` refuses the options that
  scale or fit the keys (`scaleReplace`, `fitReplace` and the like), driven
  keys, a plug driven through a blend, several curves onto one curve, or in
  Maya 2023 and 2024 onto plugs of other names, `-copies` with `-option
  replace`, and fixed tangents onto a curve of another unit or weighting.
- `filterCurve` knows the filters `euler` and `simplify`. The first refuses
  weighted curves and a range whose keys the axes have at different times, the
  second a range of one time. A driven key curve is refused in files of Maya
  2023 and 2024, and by `simplify` in those of Maya 2022, which crashes on it.
- `listHistory` follows connections through what Maya says affects what
  for common node types, measured with `cmds.affects`, and through any
  connection of no message for the others. With `-allConnections`, and after
  edits, it may list the nodes in another order than Maya, so that `-levels`
  may stop at another of them. It refuses `-levels` with `-allConnections`
  through animation layers.
- `duplicate` and `delete -constructionHistory` keep what a history gives
  when it is made of a creator node this library computes (a `polyCube`,
  `polyPlane`, `polySphere` or `makeNurbCircle` with nothing connected into
  it), of skin clusters, blend shapes, clusters, lattices, tweaks and
  `transformGeometry` nodes, and refuse the others. So do the points and the
  boxes of a shape with a history. The deformers are refused with weights on
  their envelope, a state other than normal or passing the shape through, a
  skin cluster with a relative space, components or a scaled dual quaternion,
  a blend shape after the deformers or in tangent space, and part of a
  large rotation of a cluster by the closest way. A `deltaMush` is refused
  with a `scale` that is not even, on a part of a mesh, on faces with holes,
  and with a `distanceWeight` on edges of no length or so far from 0 that the
  weights of a vertex cancel out.
  `duplicate` also refuses components and pivots, for which Maya copies the
  node or nothing, instances, a deformed lattice, the handle of a
  cluster that deforms a shape, `-upstreamNodes` when a node of the DAG in a
  hierarchy feeds the ones named or with `-parentOnly`,
  and in Maya 2023 and 2024 a mesh whose creator gives it component tags,
  which Maya 2022 leaves out of the copy and Maya 2025 keeps. The copy of a
  driven node gets the values its connections give, as Maya with a viewport,
  where a batch session copies the value it worked out last, the default of a
  plug nothing read yet.
- Commands refuse the outputs of a constraint that drives one of its own
  targets, where Maya gives what it computed last. `keyframe` and
  `keyTangent` refuse a plug in animation layers. A range of times may
  be a list as well as a tuple, which Maya refuses.
- The joints of an IK handle keep the values the file stores. After an
  edit that moves the handle or its joints, Maya solves them again and
  the commands still answer the stored values. After an edit that moves
  a constraint's target, Maya may list the constraint's connections in
  another order.
- A value set on a plug an animation curve or a constraint drives is given
  until something the plug is computed from changes, as in Maya, and no
  file keeps it. A copy of a node with a blend Maya has not computed yet
  may get other values than Maya's.
- `animLayer` refuses several layers at once and the edits of a parent
  (`-parent`, `-moveLayerAfter`, `-moveLayerBefore`).
  `delete` refuses a layer that scales,
  after which Maya gives the plug another value than the one shown.
- `hide` of vertices, edges or faces of a mesh is refused, Maya puts the faces
  in a set of hidden ones.
- A constraint command given a node that has a constraint of its type
  refuses an offset for an aim or a scale constraint. `keyframe -query` of a
  node or compound several curves drive is refused for Maya 2023 and 2024,
  whose order was not measured. The default display layer does not list the
  holders Maya keeps under a shape with curves on it.
- A parent constraint with `useDecompositionTarget` is refused. A no
  flip blend of several targets reads what the constraint gave last from
  the file, as Maya does once it opens it.
  The angles a constraint gives follow the rotation the file stored
  last, a file Maya never evaluated gives those nearest zero.
- `addAttr -proxy` refuses a compound, a multi, an attribute that is no
  number, and an enum or limited attribute of the node type.
- `instance` refuses a transform or a joint with no child, which Maya puts
  under a new transform, `-leaf` and `-smartTransform`, a node that is an
  instance or under a shape, a node whose children have components in a
  set, and an instance after which Maya lists the paths of a child in
  another order than the model. `reorder` refuses a node above an
  instanced node.
- `expression` refuses calls to functions it does not evaluate but `noise`,
  `rand` and `gauss`, MEL commands written without backquotes, attributes of
  time, an `-object` the scene lacks, `-edit`, `-alwaysEvaluate`, `-animated`
  and the other query flags. An expression with an error Maya finds in its
  types, as `^` between numbers, or in statements not evaluated here, as
  `switch`, is made here.
- `makeIdentity -apply` refuses an instance, which Maya leaves as
  it is, a mirrored mesh with `-preserveNormals` and normals to keep, a joint
  or a transform above some kinds of nodes, a value one connection drives
  whole that is not at rest, and a
  node named after one under it, whose points Maya then moves. A frozen mesh
  in a scene in another unit than centimetres has its points within 32 bit
  float rounding of Maya's. `curve` makes open curves, and edits none.
- `rotate -worldSpace -forceOrderXYZ` of one or two axes refuses a node of
  another rotate order than xyz. `xform` takes no `-rotateTranslation`,
  `-scaleTranslation` nor `-rotateAxis`.
- `referenceQuery -editStrings` of a foster parent raises an error, where
  Maya gives an empty list, and so does `addAttr -query -exists` of a plug
  whose node name several nodes have, where Maya gives `False`.
- `listAttr` of a particle leaves out `lifespan`, `lifespanPP` and
  `lifespanPP0`, and of a blend shape `weightList.weights`, and names its
  `weight` with no dot where Maya writes `.weight`. The attributes plugins add
  to `time1` or a cloth may come in another order.
- `namespace -relativeNames` cannot be turned on, and the namespaces no
  node is in and the current one last for the session, as in Maya.
- The commands about Maya's session answer as a batch session that read
  the file: `optionVar` starts with no preference, `pluginInfo` knows the
  plugins the file requires, `undoInfo`, `refresh` and `dgdirty` change
  nothing, `help -popupMode` and `displayPref -materialLoadingMode` keep
  what they are given.
- `referenceEdit` only removes edits. On a reference that is not loaded it
  refuses a local node or plug as the target of connection edits, of which
  Maya drops more than those of the plug. On a loaded one it refuses edits
  that delete an attribute, the removal of which crashes Maya, and edits
  Maya failed to make. `scaleKey` refuses a key moved onto another, which Maya
  lands a tick later, and new ranges of keys with fixed tangents. `delete
  -inputConnectionsAndNodes` refuses a node that
  is no transform, and a driving node that nodes outside the DAG drive,
  which Maya keeps where a plain delete may not. The plug keeps the value
  it had, so a driver whose output is not known is refused as for
  `disconnectAttr`. The key commands refuse a node named alone that a
  curve drives on a plug of no known kind.
  `duplicate -parentOnly` refuses a node named twice or with a node above
  it, and so does `-name` with `#` for a node named twice,
  `pickWalk` a node under a shape, and a constraint command a constraint
  named as its own target. `getAttr -time` refuses a plug driven twice,
  by a connection into it and one into a compound above it.
  `evaluationManager` knows
  the mode `off`. `pickWalk` walks DAG nodes.
- `sound` reads the length of wave files. Maya writes the end of a sound in
  the node once it has played or been asked its length, py_maya_scene answers
  the length and writes nothing. `convertUnit` takes one value.
- `reverseCurve`, `closeCurve` and `reverseSurface` refuse shapes with a
  history, tweaks or component tags and trimmed surfaces, and `closeCurve`
  keeping the shape of the curve.
- A curve, a surface or a lattice whose points connections place gives those
  points, but refuses to have them moved, frozen or duplicated. A second
  deformer on a curve or a surface whose tweaks are connected is refused too.
- `attachCurve`, `rebuildCurve`, `rebuildSurface`, `fitBspline`, `loft` and
  `duplicateCurve` make no history, so `constructionHistory=False` is needed
  where Maya's default is on, and refuse to change a shape with a history,
  tweaks or component tags. Points agree with Maya to about eight digits after
  a `rebuildCurve` through samples, to the last ones otherwise.
- `attachCurve` takes curves of one degree and keeps the knots repeated where
  they meet. Of three curves or more it refuses two at the same place, one
  named twice and one that ends where it starts. `rebuildCurve` and
  `rebuildSurface` know `rebuildType` 0. `rebuildCurve` refuses to fit more
  spans than the samples of a short curve tell, where Maya's points swing away,
  and a closed curve of degree 2 to 2 spans, where Maya can make 3.
  `rebuildSurface` refuses `fitRebuild`, closed and rational surfaces, surfaces
  with component tags and repeated knots. `loft` refuses rational curves,
  `polygon`, to close a smooth surface of two curves, and curves whose first or
  last span has no length, which Maya lofts between equal ones only.
  `duplicateCurve` refuses `local`, a part of an isoparm and an isoparm across
  a range of no length, `pointOnSurface` several values at once, a rational
  surface and the normal at a pole. `select` refuses a place on a surface
  (`.u[0.5]`).
- `polyUnite`, `polySeparate`, `polyDelFacet`, `polyMergeVertex`,
  `polyMergeUV`, `polyNormal`, `polySoftEdge`, `polyNormalPerVertex`,
  `polyTriangulate` and `polyCreateFacet` take `constructionHistory=False` only
  and refuse a mesh with a history and an instanced one. They are measured in
  Maya 2022 and 2025. Files of the versions between are refused where the two
  differ, for `polyUnite` and for meshes with components in sets or tags.
- `polyMergeVertex` refuses faces with holes and faces of more than four
  sides that touch themselves once merged. When three vertices or more of
  neighbouring faces merge into one, a UV or two can differ from Maya's.
  `polyUnite` with `mergeUVSets` 2 can list the sets in another order.
  `polyMergeUV` refuses UVs that are each near some of the others only, where
  Maya's result depends on the one it starts from. `polyTriangulate` takes
  triangles and quads, and refuses a quad folded on itself and one with a half
  much smaller than the other, where Maya cuts off a corner by a rule that was
  not found. `polyNormal` takes the mode 0 only. `polyNormalPerVertex` lets
  normals go and reads them but sets none, and refuses vertices whose faces
  are not one fan.
  `polyCreateFacet` refuses `subdivision`. An empty `name` is refused.
- `polyExtrudeFacet`, `polyExtrudeEdge`, `polySmooth` and `polyToCurve` take
  `constructionHistory=False` only. Extrusions know `localTranslateZ`,
  `divisions`, `keepFacesTogether`, `smoothingAngle`, and `offset` for edges.
  They refuse a twist, a taper, a thickness, a pivot or an `inputCurve`, faces
  with holes and edges of more than two faces, `polyExtrudeEdge` also files of
  Maya 2023 and 2024, faces that look opposite ways, an `offset` of an edge of
  no length and a few rows that leave an open border. Points are within 32 bit
  float rounding of Maya's. After an `offset` along several edges in a row, one
  border edge can stay hard where Maya leaves it smooth, by a rule that was not
  found.
- `polySmooth` divides a whole mesh as Catmull and Clark do. It refuses some
  of the faces only, creases, faces with holes or that look opposite ways, the
  OpenSubdiv ways and `smoothUVs` with another `keepMapBorders` than 1.
- The polygon commands refuse a mesh with pinned UVs whose UVs they change,
  and a mesh of a referenced file.
- `polyPlanarProjection` and `polyProjection` are flat projections with
  `constructionHistory=False`, of faces named one by one, and refuse camera and
  perspective ones and faces seen edge on, by `polyProjection` only when the
  scene does not count in centimetres. `polyForceUV` knows `unitize`, of
  faces with four sides. `polyTransfer` gives the UV sets of a mesh joined the
  same way, and refuses vertices and colours.
- `transferAttributes` makes its node with any flag, but the points and the UVs
  it gives are only worked out from one mesh, with `searchMethod` 3, by the
  place in the world or in the mesh, by UVs, by component or by topology. The
  UVs by component and topology only. Normals, UVs of a mesh with none or of a
  vertex with no face, the colours of a mesh that has some, UVs on a seam and
  a part of the target are refused, and so are its queries. Between meshes of
  other faces, the UV sets the target lacks are refused, as Maya hides them
  until the history goes.
- `getAttr` of the UVs or colours of a set gives those of the mesh as its
  deformers make it, and 0 when a creator such as `polyPlane` alone makes it, as
  Maya does until it computes the mesh.
- `polyInfo -edgeToVertex` tells an edge soft after `transferAttributes` of
  normals where Maya tells it hard, because of rounding.
- `polyCompare` of UVs that differ and a `nonLinear` of parts of a turned shape
  are refused for files of Maya 2023 and 2024, as 2022 and 2025 differ.
- `polyCylinder` and `polyCone` make new meshes only, with no round cap, and
  refuse their edits and queries. `createUVs` 3 of a cylinder is refused for
  files of Maya 2023 and 2024. The same goes for the edits and queries of
  `nurbsPlane` and `cylinder`.
- Not handled, as their results are not followed: `polyAutoProjection`,
  `polyCylindricalProjection`, `polyPoke`, `polyCircularize`, `polySplitEdge`,
  `polySplitVertex`, `polyMoveEdge`, `polyUVOverlap`, `polyUniteSkinned`,
  `polyMultiLayoutUV`, `polyGeoSampler`, `uvSnapshot`, `untangleUV` and
  `revolve`.
- `polySoftEdge` leaves an edge of three faces or more, and one its two faces
  walk the same way, hard. In Maya the answer depends on what the session did
  before.
- A polygon command selects what it leaves in place of every other component
  of the mesh. Maya keeps those of other kinds when they were selected after
  points of the mesh had moved, or before `delete` took some of its faces.
  There, `polyHole` of a mesh whose points have moved selects the faces one
  command later.
- `listAnimatable` leaves out the elements a node makes for itself before any
  is set, such as the two first colors and values of a `remapValue`.
- Adding components to a set whose object group on that mesh was left empty is
  refused. `sets -clear` drops such a group, where Maya keeps it.
- `polyToCurve` knows the degrees 1 and 3, and refuses a mesh shown smooth
  unless `conformToSmoothMeshPreview` is off. `polyChipOff` is not handled.
- `polySelectSp` refuses loops of faces, and loops of vertices in files of
  Maya 2023 and 2024 where 2022 and 2025 differ. `polySelectConstraint` knows
  the modes 0 and 3 with `type`, `where`, `size`, `order` and `length`, and
  does not limit what `select` picks. No walk goes along an edge that faces
  walk twice the same way. In Maya `polySelect`, `polySelectSp` and a
  `polySeparate` that finds one piece also make the border edges of the mesh
  hard, here they change no mesh.
- `polyInfo` takes one mesh or component with `faceToVertex`,
  `edgeToVertex` or `faceNormals`, and does not know `nonManifoldUVs` and
  `nonManifoldUVEdges`.
- `polyEditUV` and `polyMoveVertex` refuse a mesh with a history.
  `polyMoveVertex` moves along the normals only, with
  `constructionHistory=False`, and refuses faces that look opposite ways.
- `colorManagementPrefs` reads `defaultColorMgtGlobals`. It turns colour
  management and the output transform on or off, and refuses a name of a
  space, a view or a configuration that is not the one in place, which
  Maya checks against its colour configuration. `editRenderLayerGlobals`
  knows the default render layer only. `displaySmoothness` refuses curves
  and surfaces.
- Rig queries read what the nodes store. Skin weights come from the
  weight lists, constraint, IK and blend shape queries from connections.
- Points, boxes and topology come from what a shape stores or what its
  history gives. Counts, components and UVs of a mesh whose history keeps the
  topology come from its original shape, whatever deforms it. The
  boxes of lights, plugin shapes and `gpuCache` nodes whose file exists
  raise `NotImplementedError`, and so do `pointPosition` of UVs and of the
  edit points of shapes with repeated knots. Numbers that come from mesh
  points differ from Maya's after the seventh digit, Maya holds them as 32
  bit floats.
- A command checks what it refuses before it writes, so a refused edit
  leaves the file as it was. `sets`, `ikHandle`, `spaceLocator`, `joint`,
  the primitives and the deformers still make their nodes before they set
  the values of flags, and a value Maya's limits refuse then leaves the new
  nodes. `keyframe` and `setInfinity` change the curves before the one they
  refuse.
- `reorder` is refused when a node to re-place is an instance or has one
  under it. `duplicate -name` to a name a node has, a constraint on a plug
  that is locked or connected, and a deformer on an instanced shape or on
  one with components in sets, as faces with a shader of their own, are
  refused. `rotate` refuses points named both before and after a transform.
- `filePathEditor` lists and changes the paths of `file`, `audio`,
  `imagePlane` and reference nodes, and of Arnold's nodes when the file
  requires Arnold, those Maya was seen to list. It refuses a
  plug that is driven or locked, a new path that is relative, which Maya puts
  in the folder of its project, and a folder for `-listDirectories`.
- `listAttr -multi` of a whole node is not handled, Maya lists the
  elements it made, which depends on what was asked before. It is handled
  on a plug and with `-string`, with the elements the file sets or
  connects. `listAttr` of a multi with aliases needs `-multi`.
- `listAttr -settable` goes by what Maya 2022 and 2025 answer for a new
  node of each type. The attributes plugins add are all taken as settable.
- `listAttr -category` knows the categories the file's `addAttr` give, not
  those Maya gives its own attributes.
- `ls -visible` goes by the `visibility` of a node and of the nodes above
  it, as Maya does. It refuses a node whose visibility is driven.
- `about -apiVersion` gives the number of the first release of a version
  (20250000), files do not tell the update of the Maya that saved them.
- `optionVar -list` lists what the scripts set, Maya its preferences too.
- The commands that need the scene evaluated are not handled.

After each edit `Scene.cmds` makes, the scene, the file it saves and the file
it converts to answer what Maya answers after the same edit, and Maya 2022
and 2025 read the saved files back with those answers. What the edits refuse
where Maya does not, with `NotImplementedError`:

- `setAttr` on a number Maya computes, as the output of a curve, which
  Maya takes and computes again, and with `-type` on several plugs.
- `setAttr -type matrix` from the values of a transform (`"xform"`), and
  of a matrix Maya computes, which Maya takes until it computes it
  again. Also `setAttr` on a plug of no known kind, an attribute of a
  plugin type whose dump is missing.
- `lockNode` on a default node, since Maya does not save that lock.
  `lockName` locks the name until the scene is closed, as in Maya, which
  does not save it.
- `parent -addObject` of a node that is an instance already, of a node with
  components in a set, or where Maya would list the new path before the
  others. `parent -removeObject` with other flags.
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
- `addAttr -edit` of a limit that moves the default of a multi whose elements
  the file sets.
- `deleteAttr` of an attribute of no known kind.
- `createNode` of a node type Maya was not measured on, such as a plugin
  type or one Maya lacks, of which it makes an `unknown` node. Also under a
  shape or under an instanced node, and a name that starts with `|` given
  with a parent.
- `delete` that takes along a constraint or a history this library does
  not compute, which leave values and a shape Maya computed. `delete
  -constructionHistory` of a mesh that shares a deformer with others in Maya
  2023 and 2024, or that empties a set. `delete` of a reference node, of a
  node above an instanced one, of a node a reference edit names,
  `-staticChannels` of a curve with a tangent of its own, and the flags the
  commands page does not list.
- `parent` of a node outside the DAG, which Maya takes for the members of
  a set, of an instanced node, of a node above an instanced node whose
  other parent stays, and a move after which Maya, which lists the paths
  of an instanced node in the order of the DAG, lists them in another
  order than the model. Also of a node under a shape or under a
  shape, of a shape under its own transform, after which Maya moves the
  transform under another node given, and with `addObject`. Without
  `relative` under parents that move it, a joint with an offset parent
  matrix is refused. Without `relative` under parents that move nothing,
  the node moves as with it.
- `select` of an instanced node, which Maya selects by its path, and of
  the components of an instanced shape by another path than its first.
- `sets` of an object after its own faces in a shading group, both of which
  Maya makes members.
- `sets` of plugs, of components of a shape with history, where Maya puts
  `groupParts` nodes, of an instanced shape, and
  of components in a set of a partition that is no shading group. A plugin
  shape given to a shading group. Maya keeps the faces no shading group has
  as its session last counted them, so it may list them in other ranges,
  or list them only once the file is open again.
  An object group emptied in Maya's session keeps its element there.
- Commands that take one object refuse several, a pattern that finds
  several included, where Maya takes the first or each of them.
- `matchTransform` with a matrix that has no scale along an axis. `move`,
  `rotate` and `scale` of the points of a shape whose history is not followed,
  of a trimmed surface, or with one axis flag. `move -objectSpace` of a node
  along some axes to a place. `scale -worldSpace` by factors that differ of a
  node above an instance or a shape whose history is not followed. Moved
  vertices of a mesh in a scene in another unit than centimetres are within 32
  bit float rounding of Maya's, and their tweaks are written from the first
  vertex up to the last one moved, at zero where Maya writes none. `polyEvaluate
  -accurateEvaluation` but of a bounding box or an area. `xform -query` of a
  node whose world matrix has no scale on an axis. An edit that places a joint
  that has a shear.
- `addAttr -query` of a path below an attribute of the node type, which
  Maya answers for some and raises for others, and `addAttr` of a `byte`
  or `char` whose default falls out of 0 to 255, which Maya gives and then
  reads back as zero.
- `setAttr` of `renderLayerManager.currentRenderLayer`, which takes the
  number of a render layer only.
- `parent` of a node named alone under itself as the node selected last.

`getAttr` of a plug that takes any data, as a shading group's
`surfaceShader`, gives `None` once it is disconnected. Maya keeps what it
was passed until the file is read again, the plug is not stored.
- `connectAttr` of a number to a compound of numbers in another unit,
  which Maya connects through a conversion node.
- `xform`, `move`, `rotate` and `scale` of a node a constraint drives
  through a whole compound, `constraintTranslate` into `translate`.
- Constraints given a set.
- Constraints driving a node with a rotate axis.
  `getAttr` of what a scale constraint with several targets and an offset
  gives, Maya then keeps an offset per target the node does not show.
- `skinPercent` that names every free influence and a locked one, where
  Maya 2025 gives weights that do not add up to 1, with `relative` and
  `zeroRemainingInfluences`, which gives weights above 1, pruning or
  normalizing with locked influences, and with weights normalized after the
  edit. `skinCluster -edit` with `addInfluence` and `removeInfluence`
  together, `removeInfluence` with locked weights and `smoothWeights`, and
  `-unbind` of a shape that has other deformers or a bind pose another skin
  cluster uses.
- `percent` of other deformers than clusters and delta mushes.
  `cluster -edit -geometry` and `deformer -edit -geometry` with components,
  and a mesh added to a skin cluster. `disconnectAttr` of the shape a
  deformer gives. `reorderDeformers` of a transform or a handle in place of a
  deformer.
- The points a `softMod`, a `nonLinear`, a `wire` or a `tension` gives are
  known while it is at rest, with its handle, its curves or its settings where
  they were made. `wire` refuses `groupWithBase`. `nonLinear` refuses a joint.
- `deformerWeights` writes and reads the weights of the skin cluster of one
  mesh or curve. It refuses several deformers, other kinds, `shape`,
  `vertexConnections`, a `method` other than `index`, and no `path`, where Maya
  takes the folder of its project. As in Maya, its `path` takes no environment
  variable, and nothing is written in a folder that is not there.
  `copyDeformerWeights` raises Maya's errors and refuses to copy.
- `sculptTarget` refuses an in-between, a target whose mesh is there and one
  with no alias, `blendShape -flipTarget` a target in tangent space and a shape
  with two sides that differ. `mirrorTarget` is not handled. A flip goes by the
  shape as computed, where Maya flips nothing of a shape its session has not
  computed yet.
- `cacheFile` attaches caches that exist and tells what they hold. It writes
  none, and refuses a path with no extension and a plug with no channel.
  `cacheFileCombine` refuses `object`, `keepWeights` and a blend of several
  channels. Maya also writes a list of the files a cache reads in the scene,
  and hides `time1` in the history, which files it reads back do without.
- `normalConstraint`, `tangentConstraint` and `pointOnPolyConstraint` refuse a
  place as near several points, on a hard edge or on a seam, and the vertices
  of faces that are no quads or triangles. A `pointOnPolyConstraint` goes by
  the one UV set of its mesh.
- After a deformer goes in front of a chain, `listHistory` and
  `listConnections` give the same nodes as Maya in another order. Maya keeps
  an order of connections per node, a file one list of them all.
- `createUVs` layouts of primitives but those the commands page lists, and
  creator nodes with something connected into them. Sphere points and circle
  control points differ from Maya's by its own rounding, under 1e-6.
- `setKeyframe -insert` on weighted curves. `lattice` with `objectCentered`
  and a scale or rotation, or around a flat box in Maya 2023 and 2024.
  `cluster` and `lattice` of a group with a hidden group in it, of UVs or face
  corners named with other components, and of a transform with what is under
  it, where Maya deforms the original shape too. `polyColorPerVertex`
  on meshes with holes, sets that are not RGBA, corners that share colours,
  and queries of several vertices or of a vertex whose corners differ.
  `joint -orientJoint` but `xyz` with y or z up or down, on joints with
  several children, scales or rotate axes. `joint -edit` with `-rotationOrder`
  of a joint that is turned, with `-orientation` under a turned node, and with
  `-component` and anything but a position. `copySkinWeights` by `rayCast`, by
  the closest vertex in UVs, by the UVs of a vertex on a seam, from a mesh with
  faces of more than four sides or with holes, to or from a mesh with other
  deformers, or that mirrors a skin whose sides do not match point for point
  and joint for joint or that is out of its bind pose. The weights it mixes
  within a face are within 1e-6 of Maya's, which uses 32 bit floats.
  `blendShape -resetTargetDelta` of a target no shape gives. `ikHandle -edit`
  with another solver, and a spline one.
- Deformers made on a mesh whose history is other than a chain of skin
  clusters, blend shapes, clusters, delta mushes and lattices, bind methods
  but the two of distance, binds to a joint and to some of the joints under
  it, relative in-between targets of deformed shapes, colour set edits of sets
  that hold data a copy or a delete would rewrite, `undo`, `renameAttr` of an
  attribute the file does not add, and `listSets` of a deformer's set.
  `bakeResults` of plugs a curve or a layer drives, with no range, that
  leaves out repeated samples, or turning past a half turn between
  samples. An IK handle leaves its start
  joint's rotation as it is, where Maya's solver leaves a rounding of
  about 1e-14 degrees.
- `loadPlugin` marks a plugin loaded for `pluginInfo` without looking for
  it, and its node types come from `add_node_types`. `pluginInfo` has no
  `path`, nor `internalVar` a `mayaInstallDir`, which a file does not tell.
- `shot` refuses a scene with several sequencers and the edits of `mute` and
  `lock`. It leaves the current time, which Maya moves to the shot its
  sequencer is in each time shots are made or changed. `sound`
  refuses to change the offset and the trim of a sound a shot plays, and `shot`
  the edits of a sound several shots play.
- `setKeyframe` with no value keys what the plug gives now, where Maya keys
  what it gave when its session last read it.
- `uvLink` refuses `break`, `isValid`, a query by UV set and a texture with a
  placement of another kind. The order of its answers is that of the file, Maya
  gives its session's.
- `imagePlane` reads the size of PNG, JPEG and EXR files. It refuses a name that
  ends with a digit, edits and queries. `gravity` refuses several objects, a
  curve or a surface, edits and queries.
- `mute` only answers queries. `dagPose` saves a pose and tells its members,
  it does not restore one. A bind to joints whose bind pose no skin cluster
  uses is refused when that pose is locked, and one to joints in two bind poses
  when a skin cluster uses only one of them, as Maya takes either. `scriptNode`
  refuses the type that holds the interface. `createRenderLayer` leaves the
  default layer the current one, and makes no `renderSetup` node, which Maya
  makes for its interface.
- `allNodeTypes` lists every type Maya 2022 and 2025 know with their plugins,
  where a session only has those of the plugins it loaded.
- Plugin commands are not handled, `cvWrap` and `nearestPointOnMesh` among
  them, nor are `rigidBody`, `connectDynamic`, `exportEdits`, `colorIndex`,
  `colorManagementConvert` and `help -list`.

Some node types refuse connections by rules of their own, as Alembic's
cache node refuses its own `nodeState`. `connectAttr` makes those
connections.

### References

`file` makes, loads, unloads, removes, imports and cleans references, and
gives one another namespace. Loaded nodes take every command, and what is done
to them is saved as reference edits.

- A referenced file with references of its own made with `-renamingPrefix` or
  `-defaultNamespace` is refused.
- Once a referenced node is edited, or a node of the scene in a way that
  changes the edits of a reference, a save writes the edits of every loaded
  reference again, in the order Maya writes them. Other edits leave them as
  the file has them.
- After `remap_paths` and `replace_strings` the references are loaded again,
  from their new paths.
- A reference that shares nodes with the scene (`file -sharedNodes`,
  `-sharedReferenceFile`) stays unloaded, with a warning, and keeps what it
  shares when the scene is saved or converted.
- `renameAttr` on a referenced node, `instance` of a referenced shape,
  `bakeResults -preserveOutsideKeys` and new keys on a curve of a referenced
  file are refused.
  Animation layers, proxy attributes and sets of components on referenced
  shapes were not measured and are refused too.
- The group `file -groupReference` makes keeps its pivots at the origin, with
  a warning, when the box of what it holds cannot be worked out.
- `file -reference -groupReference` needs a `-groupName`. `file -edit
  -namespace` refuses a namespace two references share and a reference in
  another namespace than the current one.
- A mesh or a curve that a plug of an unloaded reference gives is not kept in
  the placeholder.
- `rename`, `parent` and `group` of a local node that holds nodes of an
  unloaded reference rewrite the edits of that reference. Maya keeps the old
  names there and drops the parent edit once the node has another name.
- After `file -importReference`, the file keeps the light links of the
  imported nodes, which Maya loses on saving.
- `file -import` takes `.ma` and `.mb` files. It refuses the flags of edit
  files (`-applyTo`), `-importFrameRate`, `-importTimeRange`, references in a
  namespace the scene has, animation layers when the scene has some or with
  `-renamingPrefix`, `-groupReference` of a file with references, nodes under
  the default cameras, and a `-namespace` of several levels with a current
  namespace.
  When the scene has no `sceneConfigurationScriptNode`, the one of the file
  brings its playback range.
- `ls` of `-materials` or `-textures` with other types, and of
  `-dependencyNodes` with a type, is refused.
- Time values of placeholders are written in seconds as Maya does. Maya reads
  them back as frames.
- Maya lists the edits of a connection made again in the order of the
  session. That order is not in the file and may differ.
- `loadReference` of a missing file raises `RuntimeError` as in Maya, which
  can also ask for another path.
- `file -edit -namespace` and `-importReference` keep the edits of a nested
  reference that is not loaded. Maya loses some of them.
- `setAttr` on `pt[n]`, and moved points of referenced curves and surfaces,
  are refused, `move` on the vertices of a referenced mesh is handled. So are
  new skin weights on a referenced skin cluster.
- Until Maya computes the scene again, a plug that lost its source shows the
  last value of the session. py_maya_scene shows what the file keeps. The
  copy numbers of files, the order of `ls` and of set members after a second
  load follow the session too.
- A relative `scale` of a referenced node with a connected `translateX`, or a
  pivot moved in a referenced node, leaves an edit of the unchanged
  `translate` in Maya, not here.
- An edit that sets a value over the curve of a referenced node shows once the
  scene is open again in Maya, until it reads the curve. py_maya_scene shows
  what the curve gives, and writes that value when it writes the edit again.
- With one of two connected references unloaded, Maya also lists the
  connection on the other one as it was, next to the one to the placeholder.

### Exports

`file -exportSelected` and `-exportAll` write a `.ma` or a `.mb` file with the
nodes Maya would write.

- An export that would take a reference that is not loaded is refused. Maya
  leaves the reference out with no warning.
- A plug in the selection, and a curve drawn on a surface exported without
  that surface, are refused. So is an export that keeps references and leaves
  out a node that drives one it takes.
- `-constructionHistory`, `-channels`, `-constraints`, `-expressions` and
  `-shader` hold for the call they are given to. In Maya one that is off stays
  off for the exports after it, until it is given again.
- The file keeps every `requires` of the scene. Maya writes only the plugins
  the exported nodes use.
- `-options` is accepted and changes nothing.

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

- A file that adds an extra parent before the node's own one in the order
  of the DAG gives the node's paths in the wrong order. Maya lists them in
  the order of the DAG, the model the stored parent first.

- Referenced nodes and default nodes cannot be renamed.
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
