# File Format

What is known of Maya scene files, learned from files Maya writes: fixtures
saved by Maya 2018, 2022, 2024 and 2025 (`samples/models/`), each scene saved
as both `.mb` and `.ma`, and a read-only sweep of 4076 production files (771
`.mb`, 3305 `.ma`). The attribute value layouts were also measured on probe
scenes saved by Maya 2022, 2025 and 2027, one setting per variant, and on
`.mb`/`.ma` twins that Maya 2022 saved from 17 production scenes. "Observed"
marks rules seen in every file so far but not yet probed further.

## Maya Binary (`.mb`)

### Container

`.mb` is an IFF variant, 64-bit flavour (`FOR8`) for every Maya 2018 to 2025
file. Values are big-endian.

| Part | Bytes | Notes |
|---|---|---|
| tag | 4 | `FOR8`, `LIS8`, `CAT8`, `PRO8` for groups, any 4 bytes for data |
| reserved | 4 | Not initialised by Maya and ignored on read (zeroed copies open in Maya 2024) |
| size | 8 | u64. Excludes the header and any padding |
| form type | 4 | Groups only: the first 4 bytes of the body |

- Data chunks are padded with NUL bytes to a multiple of 8, counted from the
  start of their data. Children of a group start right after its form type, so
  chunk starts are usually *not* 8-byte aligned in the file.
- Groups are never padded: their size is always 4 + the extents of their
  children.

### Layout

```
FOR8 Maya
  FOR8 HEAD            header
  FOR8 FRDI            one per reference (file -rdi)
  FOR8 FREF            one per reference (file -r)
  FOR8 <type id>       one per created node
  FOR8 SLCT            one per default node with edited attributes (select -ne)
  FOR8 PING            one per extra parent of an instanced node (parent -add)
  LIS8 CONS
    FOR8 CONN          connections and relationships
  FOR8 HEAD            trailer
```

### Header (`HEAD`)

| Chunk | Content | `.ma` twin |
|---|---|---|
| `VERS` | Maya version (`2022`, `2018ff09` for Maya 2019) | `requires maya` |
| `UVER`, `MADE`, `ICON`, `INFO` | Strings, `undef` so far | |
| `CHNG` | Save date | `//Last modified:` |
| `OBJN`, `INCL` | Object count, reference paths | |
| `LUNI`, `TUNI`, `AUNI` | Linear, time and angle units | `currentUnit` |
| `TDUR` | 141120000 (ticks per second) | |
| `FINF` | `key\0value\0` | `fileInfo` |
| `PLUG` | `plugin\0version\0requires flags\0` then repeated `nodeTypeName\0` + 4-byte type id | `requires` |

`PLUG` maps plugin node type ids to names, so plugin nodes can be named without
the plugin. Two production type ids (`0x58000300`, `0x58000301`) are not
listed by any `PLUG` chunk of their files. A `.ma` names plugin node types in
its `requires` statements but never their ids. A `.mb` node whose form type is
not the id the plugin registers opens as an `unknown` node with no values,
plugin loaded or not. `PLUG` lists the plugin's data types the same way,
after its node types. Maya 2022 saving a file without the plugin keeps the
`requires` flags but lists no type ids.

A few node types exist in GUI Maya only, mayapy cannot create them.
`nodeGraphEditorInfo` (`NGEI`), the Node Editor's saved tabs, is the one
files hold, in 73 of 298 production `.mb` and 221 of 822 production `.ma`.

### References

- `FRDI` (`file -rdi`): one per reference at every depth, the references of
  referenced files included. A u32 depth (1 for this file's own references),
  then `path\0namespace\0`, a flag byte, a deferred flag (1 for `-dr 1`),
  `refNode\0`, padding, the `-op` options string, the file type
  (`mayaBinary`, `mayaAscii`). The flag byte is 1 for a namespace (`-ns`), 0
  for a renaming prefix (`-rpr`) and 2 for a prefix in the default namespace
  (`-dns -rpr`). The prefix then takes the place of the namespace. After the
  file type come the kinds of nodes the reference shares with the scene, a
  u8 count then one byte each in ascending order, 0 for `displayLayers`, 1
  for `shadingNetworks`, 2 for `renderLayersByName` and 3 for
  `renderLayersById`, and a last byte, 1 for a shared reference file
  (`-sharedReferenceFile`).
- `FREF` (`file -r`): one per top-level reference, the same layout without the
  depth and with 9 NUL bytes at its end. Its deferred flag is always 1, like
  the `-dr 1` of every `file -r` line; only `FRDI` tells deferred references
  apart.
- Paths are stored unresolved: environment variables kept, and no `{n}` copy
  number for a file referenced twice (Maya adds it on load).
- The `-op` string caches the referenced file's own header, its `INCL`
  references included. Deferred references have none.
- Opening a scene, Maya loads the references its own `-rdi` lines do not
  defer, nested ones included. The lines of the referenced files do not count,
  a nested reference the scene defers or does not list stays unloaded. A
  reference saved unloaded has no lines for those under it.
- Maya reads a referenced file at its path, a relative one from the folder of
  the file that makes the reference. When there is none, it takes a file of
  the same name in that folder. With no file at all the reference stays
  unloaded, and the next save defers it.
- A reference that leads back to a file above it is not made.
- The trailer `INCL` lists the top-level reference paths, in `FREF` order.
- The reference node (`REFN` group) holds a `REFE` chunk (its `ed`
  attribute): the reference edits, see below.

### Reference edits (`REFE`)

The value (after `ed\0` and the flag byte) is the owning reference node name,
then two sections with the same layout: a u32 group count, and per group a
reference node name, a u32 edit count and the edits. The first section holds
the edits not made: every edit of a reference that was not loaded when the
file was saved, and those Maya could not make on the loaded nodes. The second
holds the edits made. A loaded reference has its own empty group in the first
section, a reference unloaded in the session one in the second. Each edit is a u32 kind and NUL-terminated strings, as in the
`dataReferenceEdits` lines of `.ma` files:

| Kind | `.ma` command | Strings |
|---|---|---|
| 0 | `parent` | node, new parent, flags (`-s -r `) |
| 1 | `addAttr` | node, long name, short name, arguments |
| 2 | `setAttr` | node, attribute, MEL arguments (` -type "string" "P:/a.exr"`) |
| 3 | `disconnectAttr` | source plug, destination plug, flags (`-na`) |
| 4 | `deleteAttr` | node, attribute, flags |
| 5 | `connectAttr` | u32 side, then: side 3 or 4 (the referenced plug is the source or the destination, the other one is of this file): reference node, plug, placeholder, extra; side 1 or 2 (the same, the other plug belongs to another reference): the same strings; side 0 (both ends of one reference): reference node, source, destination, two placeholders, extra |
| 8 | lock attribute | node, attribute |
| 9 | unlock attribute | node, attribute |

Attribute names in edits are **long** names. Nodes are full DAG paths, which
include the local nodes a referenced node was parented under
(`|localGrp|e:refCube`). A connection between a local node and a referenced
node is stored twice: as a plain `CWFL` to the reference node's placeholder
list (`aRN.phl[1]`) and as a kind 5 edit mapping the placeholder to the
referenced plug. Parenting a local node under a referenced one creates a local
`<refNode>fosterParent1` node and a kind 0 edit. The `.mb` and `.ma` twins
of one scene, saved one after the other, store different UUIDs for that
node. Maya walks the referenced nodes in DAG order, writes the kind 0 edits in
that order and puts each local node before the last under the foster parent, so
the foster parent lists them the other way round. Names in edits start from the
namespace the reference node is in: in a reference made in `cur`, a node of
the root namespace is `:loc` (`|:loc|aa:root`).

A placeholder of a reference that is not loaded keeps what its plug gave, as
a double in centimetres, radians or seconds, a string, a matrix or three
numbers, and 0 for a message. `setAttr -s 14 ".phl"` gives their count. With
the reference loaded they are all 0. A placeholder whose source goes keeps its
value too.

Locking a node is not an edit. All 786 production `.mb` files decode
with these rules and re-encode byte for byte (260k edits).

### Nodes

Each node is a group whose form type is the node's 4-byte type id: readable
tags for built-in types (`XFRM` transform, `DMSH` mesh, `RTFT` file, `AUDI`
audio, `REFN` reference, `SCRP` script), raw ids for plugin types.

`CREA` (first chunk): flag byte, `name\0`, optional `parent\0`, 16-byte UUID.
The parent is a short name, or a DAG path (`|grpA|cube`) when the short name
is not unique. Flag bits: `0x04` DAG node and `0x08` transform (checked on
48k nodes of fixtures and production files against the type hierarchy),
`0x10` locked node (`lockNode -l 1`, reference nodes are locked) and `0x40`
`lockNode -lu 1`, both measured on Maya 2025. Observed only, `0x80` no
parent and `0x01` shared (`-s`). `lockNode -ln 1` is saved like
`lockNode -l 1`.

The UUID's text form (`B6A733A0-4DD6-F4D1-E1A6-3282A7CA548B`) reads the 16
bytes as four little-endian u32 words.

Attribute chunks follow: the tag is the storage type, the data is
`shortName\0` + a flag byte + the value. Tags in production: `DBLE`, `DBL2`,
`DBL3`, `DBL#`, `FLT2`, `FLT3`, `FLT#`, `I32#`, `LNG3`, `STR `, `STR#`,
`MATR`, `CMPD`, `CMP#`, `FLGS`, `MESH`, `NRBC`, `NRBS`, `PNT#`, `VEC#`, `ATTR`
(added attribute), `ATAL` (attribute alias). `DBLE` also stores booleans,
integers, enums and times (as int64 ticks), so decoding a value needs the
attribute's type.

### Attribute flags

The flag byte of an attribute chunk holds the `setAttr` flags of its `.ma`
twin. Measured on 115k chunks of the probes and production twins:

| Bit | Meaning | `.ma` |
|---|---|---|
| `0x01` | Locked | `-l on` |
| `0x02` | Altered value | `-av` (210k records of the production twins) |
| `0x04` | Keyable | `-k on`, `-k off` |
| `0x08` | A u32 count comes before the value | `-s <count>` |
| `0x10` | Shown in the channel box | `-cb on` |
| `0x20` | Set on 98% of chunks, meaning not known | |

The keyable bit is the attribute's state, while `.ma` writes `-k` only where
it differs from the attribute's default. The lock, keyable and channel box
bits equal the `.ma` flag when the statement states it, else the
attribute's default from the schema, for 8638 of the 8639 records of the
fixture, probe and production twins, data records included. `FLGS` chunks
hold flags and no value, like `setAttr -cb on ".rx"`, plus the count when
bit `0x08` is set, like `setAttr -s 3 ".g"`. Bit `0x08` shows up on `FLGS`
and empty `CMPD` chunks only, in 78 files including 25 production files.

Maya 2022 and 2025 load the same scene from a file whose size-only records
(`FLGS` and empty `CMPD` with bit `0x08`) are removed, from a `.ma` without
its `-s` flags and size-only statements, and from a file with bit `0x20`
cleared or set on every chunk. Bit `0x20` is clear on a fixed set of
attributes (`objectSet.dsm`, `unitConversion.cf`, `mesh.vcs`, `skinCluster`
weights, `displayLayer.ufem`), with no match in the schema's flags.

- **Only while a flag is off its default.** A flags-only record exists while
  some flag differs from the attribute's default. Unlocking an attribute in
  Maya removes its record.
- **Locks reach children.** Locking a compound locks its children for
  `getAttr -l` and `setAttr`. Locking a child leaves the parent unlocked. The
  file stores the lock on the attribute that was locked only.
- **Keyable and channel box are exclusive.** Turning one on turns the other
  off: Maya writes `setAttr -k off -cb on ".tx"`, and a `FLGS` with `0x10`
  and no `0x04`. In one `.ma` statement and in one `.mb` record channel box
  wins (`-k on -cb on`, bits `0x14`, measured on Maya 2025). Across records
  the last one wins.
- **On every kind.** Compounds (`setAttr -cb on ".r"`, `FLGS r 0x30`),
  strings (`STR ` with `0x24` for `-k on`), matrices and multis carry the
  flags, and Maya reports them. On a data record (string, matrix, array) a
  clear keyable or channel box bit says nothing: Maya 2022 reports
  `aiImage.cs` keyable from a `STR ` chunk with the bit clear, the one
  record of the twins where bits and Maya disagree. A `FLGS` record after
  it turns the flag off.
- **Multi elements.** A range record's flags, lock included, are the
  multi's: after `setAttr -s 2 -k on ".mltK[0:1]"` Maya reports `mltK[0]`
  not keyable, and `setAttr -l on ".zz[0:1]"` locks `zz`, not `zz[0]`. An
  element's flags come from records of that element, and flags on the whole
  multi do not reach the elements. The size record carries the multi's
  keyable and channel box bits (`FLGS mltK 0x2c`). Maya 2025 drops the
  whole-multi flags of a DAG node's instance multis (`iog`, `pm`, `wm`) read
  from `.mb`, and keeps them from `.ma` and for other multis. Flags records
  of elements a node keeps itself (mesh `cp`) are dropped.
- **`setAttr` refusals.** Maya refuses `setAttr` on a locked or connected
  attribute ("locked or connected and cannot be modified"), and accepts it on
  an attribute an animation curve drives.
- **Multis need an index.** A `.mb` value record for a whole short multi
  (`DBLE` named `rlc`, no `[n]`) crashes Maya 2022 and 2025 on open. A child
  of a multi compound with no element index (`setAttr ".lsi"`) is refused,
  and in a `.ma` the whole open fails. Flags records on a whole multi load.
- **Whole number ranges.** Measured with `setAttr` on Maya 2025: `byte`
  keeps 0 to 255, `char` keeps -128 to 127 and wraps 128 to 255, `short`
  wraps at 16 bits, `long` refuses numbers beyond 32 bits, and `enum` is
  limited to its fields.
- **Limits.** On open, Maya resets a value beyond the attribute's hard
  minimum or maximum, or an enum value with no field, to 0 (`ovc` 254 with
  a maximum of 31, `persp.oc` -259, an enum at 510). `dump_schema.py` gives
  the limits and fields of built-in attributes.
- **Compounds.** Maya writes a compound that is not a multi element child
  by child (`setAttr ".xtxe" yes`), and ignores a record of the whole
  compound (`CMPD xtle`): of 11,320 `CMPD` chunks in the fixtures and
  production twins, all but 3 nested multis are multi elements
  (`ktv[0:1]`).
- **Creation flags.** A new node can start with keyable or channel box
  states other than its attribute's: a shape's `v` is not keyable (110 types
  in Maya 2025, 119 in 2022). A `.ma` leaves out what a new node has, so
  flags are compared with the creation state: Maya reads `.v` of a shape
  with no `-k` as not keyable. Maya's own `.ma` still writes `setAttr -k off
  ".v"` on shapes. `cacheFile.csf` goes back to the channel box on open
  whatever the file says.
- **Locked multis.** Maya writes the lock on the value records and in a
  flags record of its own, never on the size record: `setAttr -s 2 -l on
  ".zz[0:1]" 1 2; setAttr -l on ".zz"`, `FLGS zz 0x28` with the count. With
  `lightLinker1.slnk` locked, Maya 2022 cannot read its own `.mb` back
  ("bad block"), the `.ma` loads. A locked `lnk` does the same to py's `.mb`.
- **Newer attributes.** Maya 2022 refuses a `.ma` that sets an attribute
  added later (`objectSet.cscol`, `dagNode.ovca`): "has no attribute", then
  the open fails.

### Attribute values

Values are big-endian. `.mb` stores lengths in centimetres, angles in
radians and times in ticks whatever the scene's `currentUnit`, and `.ma`
writes them in the scene's units, times as frames at the scene's rate,
as measured with a scene in metres, degrees and ntsc. Matrices are never
converted, neither in `.ma` nor by `getAttr`. `xform` matrices hold
centimetres and radians in both formats, and a matrix set to translate by
1, 2, 3 in a scene in metres is stored and read as 1, 2, 3.

Loading `.ma`, Maya multiplies a value by the size of its unit. A 32-bit
attribute (`float`, `floatLinear`, `floatAngle`, the children of `float3`)
is rounded to a 32-bit float as it is read and again after the scaling, also
when `.mb` stores it as a double. Mesh points `vt` are rounded once, after the
scaling. Saving `.ma`, Maya multiplies lengths and angles by the inverse of
their unit, which can differ from a division in the last bit, and divides
times. Measured on every value of Maya 2022 and 2025 scenes in millimetres,
inches, metres and degrees, its `.ma` saved again as `.mb`.

| Tag | Value |
|---|---|
| `DBLE` | Doubles, also booleans, integers, enums and times |
| `DBL2`, `DBL3`, `DBL4`, `FLT2`, `FLT3` | Doubles or 32-bit floats, as many as the `.ma` statement lists |
| `RRGB`, `SRGB` | 3 32-bit floats, `-type "reflectanceRGB"` and `"spectrumRGB"` in `.ma`, also for `-at reflectance` and `spectrum` |
| `LNG2`, `LNG3`, `SRT2` | int32 or int16 values |
| `CMPD` | 8 bytes per child value, doubles but for times (int64 ticks), also for float children |
| `STR ` | NUL-terminated text |
| `STR#` | u32 count, then NUL-terminated strings |
| `I32#`, `DBL#`, `FLT#` | int32, double or 32-bit float values with no count, the chunk size gives it (`Int32Array`, `doubleArray`, `floatArray`) |
| `PNT#` | 4 doubles per point, no count |
| `VEC#` | 3 doubles per vector, no count |
| `MAT#` | 16 doubles per matrix, no count (`matrixArray`) |
| `I64#` | int64 values, no count (`Int64Array`) |
| `MATR` | 16 doubles, or 328 bytes for an `xform` matrix |

`.ma` writes a `matrixArray` as a count then 16 numbers per matrix, never
converted to the scene's units. It writes an `Int64Array` as a count of
32-bit halves, then the low and the high half of each number, both
unsigned (`-1` is `2 4294967295 4294967295`). Maya reads the low half as a
signed number, so when its top bit is set the high half reads as all ones,
whatever it says. It drops the last half of an odd count and wraps halves
beyond 32 bits. Measured with MEL `setAttr` on Maya 2022 and 2025, whose
`.ma` files reopen to the same `.mb` records. py_maya_scene refuses the
halves Maya would read otherwise.

`.ma` writes a range of more than a few hundred elements as several
statements (`.uvst[0].uvsp[0:249]`, then `[250:499]`, and `polyFaces` every
500 faces), whose continuations leave `-type` out. A range of one element is
written as an index (`.fc[0]`). A one-face mesh written `.fc[0:0]` loads
empty in Maya 2025. Maya loads the same
values from one statement holding the whole range, and from a `.mb` range
record split in two. `.ma` writes mesh points (`vt`) and NURBS control
points in the scene's linear unit, `.mb` in centimetres. Lattice points,
which are normalised, and UVs are written as they are. Doubles are written
with `%.17g` in matrices. Elsewhere some attributes use `%.17g` and others
15 digits when those read back exactly. Floats take 7 to 10 digits with no rule found. Negative zero is
written `0`.

The time units are written the same in both formats (`game`, `film`,
`pal`, `ntsc`, `show`, `palf`, `ntscf`, `sec`, `millisec`, `min`, `hour`,
`<N>fps`, `29.97df`). Linear and angle units are short in `.mb` headers and
long in `.ma`'s `currentUnit`:

| `.mb` | `mm` | `cm` | `m` | `km` | `in` | `ft` | `yd` | `mi` | `deg` | `rad` |
|---|---|---|---|---|---|---|---|---|---|---|
| `.ma` | `millimeter` | `centimeter` | `meter` | `kilometer` | `inch` | `foot` | `yard` | `mile` | `degree` | `radian` |

A frame lasts 141120000 ticks divided by the rate. Fractional rates are a
whole rate times 1000/1001, so `23.976fps` is 5885880 ticks a frame and
`29.97df` 4708704.

### Attributes across records

One attribute can be set by several records, alike in both formats:

- a value record and a flags record (`.r` and `setAttr -l on ".r"`);
- a parent compound's record (`.t` for `tx`);
- a range holding the element (`pt[1:166]` for `pt[5]`).

They differ in two ways. `.mb` stores a compound's children apart when they
are off their default (`ovcr`, `ovcg`, `ramp` entries' `ecr`), where `.ma`
writes the parent (`ovrgb`, `ec`). And `.mb` has size-only `FLGS` chunks
and empty `CMPD` chunks that `.ma` leaves out. When a child of an unstored
compound is set, Maya writes the whole parent (`.t` `5 0 0`). Maya 2025
writes `deformBend.dd` to `.ma` only, where Maya 2022 also stores it as a
`DBL#` record.

Maya applies a node's records in file order, so their order matters. Keys
(`ktv`) set after the tangent records (`kit`, `kot`, `kix`...) reset the
tangents. Moving the `MESH` record to the start or the end of its node
loads the same mesh. Both formats list a node's records in the same order,
but for the mesh geometry, which `.ma` writes after `pt` and other
attributes that `.mb` stores after the `MESH` record.

A range record over a multi whose child is itself a multi holds sparse
lists, like `skinCluster` weights `wl[0:13].w`: per element a u32 count,
then that many u32 index and double pairs, in one `DBLE` record (bit
`0x20` clear). `.ma` writes the same numbers (`2 0 0.9999 1 0.0001`). Maya
loads the same weights from one `wl[i].w[j]` record per weight.

Attributes the file does not set hold the value a new node of the type starts
with. That is the attribute's default, except on 112 types whose new nodes
start elsewhere: animation curves start with `ihi` 0 and `roti` 1, against
defaults of 2. Default nodes (`select -ne`) are no exception: every value a
new scene gives them off the attribute default is stored. Elements of the
multis a node keeps itself (mesh vertices, animation key tangents) are not
in the file unless set. A multi's stored size can count elements the file
does not list (`pt[0]` at its default before `pt[1:299]`).

`DBLE` stores a time as int64 ticks, 141120000 per second. Read as a double,
a positive tick count is a subnormal number and a negative one is a NaN, so
the bit pattern tells times from other values without the attribute's type.
On 40k `DBLE` values of the probes and twins, this rule found the 129 times
and nothing else. The keys of an `animCurveT*` curve, a `CMPD` chunk named
`ktv`, are pairs of an int64 time and a double, and that double holds ticks
too on an `animCurveTT`.

### Transform matrices (`xform`)

A 328-byte `MATR` value is an `xform` matrix, written `setAttr ".xm[0]"
-type "matrix" "xform" ...` in `.ma`, as on the `xm` attribute of `dagPose`
nodes. Doubles unless noted:

| Offset | Field |
|---|---|
| 0 | Scale |
| 24 | Rotate, in radians |
| 48 | Rotate order as a u32, then 4 bytes not initialised by Maya |
| 56 | Translate |
| 80 | Shear |
| 104 | Scale pivot, negated |
| 128 | Scale pivot translate |
| 152 | Rotate pivot, negated |
| 176 | Rotate pivot translate |
| 200 | Rotate axis, a quaternion of 4 doubles |
| 232 | Joint orient, a quaternion |
| 264 | Inverse scale |
| 288 | A unit quaternion with no `.ma` counterpart |
| 320 | 8 bytes. Bit `0x01` of byte 321 is segment scale compensate, byte 320 is 0 or 1, meaning not known |

`.ma` lists the same fields in the same order, without the extra quaternion,
with the pivots not negated, and ends with `yes` or `no` for segment scale
compensate. All 37 values match on the 1015 `xform` matrices of the fixtures,
probes and production twins. `getAttr` gives the composed 16-value matrix.

### Meshes

A mesh shape stores its geometry in one `MESH` chunk, named `o`, or `ci`
when the shape has `pt` tweaks, stored or given by connections. Maya loads
either name the same, but for tweaks before a chunk named `o` and for those of
connections into such a mesh, which it loses. `.ma` writes the geometry as the
`vt`, `ed`, `n`, `fc` (with the faces' `mu` and `mc` lists), `cd`, `cvd`, `pd`
and `hfd` statements. In order:

| Part | Layout |
|---|---|
| Points | u32 float count, then x, y, z 32-bit floats per vertex, in centimetres |
| Edges | u32 word count, then 2 vertex indices per edge. Bit 31 of the first one is set on hard edges, whose third `.ma` value is 0 |
| Faces | u32 word count, then a word per face edge. The low 29 bits are the edge index, bit 31 marks an edge used in reverse, written `-1 - index` in `.ma`, bit 30 ends a loop and bit 29 ends a face. A face's last edge has both, the last edge of a loop that a hole follows has bit 30 only |
| Normals | u32 float count, then x, y, z per normal, 1e20 for those Maya computes (`n`). Normals are numbered in the order the face vertices first use them. The face vertices of a vertex that smooth edges join share one, so the number of a normal is that of its face vertex only on a mesh whose edges are all hard. The list stops at the last one set. If there are any, a u32 flag, 0 when Maya saves a mesh it built and 1 once it has read the normals from a `.ma` mesh value. Its meaning is not known |
| UV sets | u32 count, then if there are any a u32 index of the current set (`cuvs`), and per set its name, a u32 float count and the u, v floats, a u32 count and an int32 UV index per face vertex, -1 for none (`mu`). A shape always has `map1`, which Maya refuses to delete. A mesh value set from MEL text with no `"uvMaps"` has no set, and then no pin blocks either (fixture `geometry`, `noUvHolder`) |
| Colour sets | u32 count, then if there are any a u32 index of the current set (`ccls`), and per set its name, a u32 representation (1 alpha, 3 RGB, 4 RGBA), a u32 float count and R, G, B, A floats per colour, a u32 count and an int32 colour index per face vertex, -1 for none (`mc`) |
| Component data | Blocks in turn for edge creases (`cd`), vertex creases (`cvd`), invisible faces (`hfd`), then pinned UVs (`pd[n]`), one block per UV set up to the first empty one. An empty block is a u32 0. Otherwise a u32 1, a u32 1, a u32 kind (2 for edges and UVs, 3 for vertices, 1 for faces), a u32 count and that many indices, then for kinds other than 1 a u32 count and that many 32-bit float values |
| Sections | Optional, up to the end of the chunk. A name, then for `gtag`, the only one so far (component tags, Maya 2022 and later, also stored as `gtag` records), a u32 count and per tag its name and a component list laid out like a `CMP#` value. A cube whose history was deleted after `polyCrease` has its tags in `gtag` records only, but Maya 2022 and 2025 put them back in the geometry when they load its `.ma` (fixture `geometry`) |

This layout reads to the last byte the 34 probe meshes of Maya 2022 and 2025
and the 515 meshes of 13 production files saved again by Maya 2022. Its
values equal the `.ma` statements of all 547 meshes of the twins. The
faces' `mu` and `mc` lists name a set by its `uvst` or `clst` index, which
can skip numbers, while the `MESH` record lists the sets in turn, so the
indices come from the sets' names. An infinite crease is written `inf` in
`.ma`. Some production `.ma` files hold crease values far beyond a 32-bit
float, such as `2.99e+262`, and tiny ones such as `1.7e-310`. The `.mb`
release of the same mesh stores them as infinite and as zero with the
value's sign.

Since the pin blocks stop at the first UV set without pins, Maya 2025
drops from `.mb` the pins of every later set. `.ma` writes all of them
(`pd[1]`), but when `pd[0]` is empty Maya loads `pd[1]` onto the first set.
`pd` counts the UV sets in turn, not by their `uvst` index. Maya 2022 and
2025 write `pd[1]` for the pins of `uvst[2]` when `uvst[1]` is gone.

The `clst[i].clsp` records of a colour set hold 4 numbers per colour for an
RGBA set, but 3 for RGB and 1 (the alpha) for alpha only, in `.ma` and in
`.mb` alike, where the attribute has 4 children. Maya 2022 and 2025 still
split a long `.ma` range every 125 colours, as for RGBA (fixture `geometry`,
`coloured`).

A `.mb` holds the UVs of each set twice, in the `MESH` chunk and in `FLT2`
chunks named `uvst[i].uvsp[0:n]`, and component tags twice as well, in `gtag`
records and in the section of the `MESH` chunk. An edit of either has to change
both.

### Mesh values

An attribute of type `mesh` other than a shape's own geometry, such as an
added attribute, a reference node placeholder `phl[i]`, an nCloth rest shape
`rsmh` or a wrap driver `ip[0].ig`, stores a `MESH` chunk of the same layout.
`.ma` writes it as one `setAttr -type "mesh"` value. Maya leaves an empty
mesh out of both formats. Maya 2022 and 2025 write this grammar, points in
the scene's linear unit:

| Words | Meaning |
|---|---|
| `"verts"` count, x y z each | Points |
| `"edges"` count, 2 vertices and 1 for smooth or 0 for hard each | Edges |
| `"faces"` count, per loop an edge count and the edges, `-1 - index` for an edge used in reverse | Faces |
| `"normals"` count, x y z each | Normals, as in the `MESH` record |
| `"uvMaps"` count and current set, per set `"mi"` name, `"uv"` count and u v each, then if there are any `"fv"` and an index per face vertex | UV sets |
| `"colorMaps"` count and current set, per set `"mi"` name, `"cc"` count and R G B A each, then `"fv"` like UV sets | Colour sets, with no representation |
| `"creaseEdges" 1 1 2`, `"e"` count and indices, `"cr"` count and values | Edge creases |
| `"creaseVerts" 1 1 3`, `"v"` and `"cr"` | Vertex creases |
| `"holeFaces" 1 1 1`, `"f"` count and indices | Invisible faces |
| `"pinUVs"` block count `1 2`, per block `"mi"` and the set index for sets after the first, `"uv"` count and indices, `"pin"` count and values | Pinned UVs |
| an empty line, `"gtag"` count, per tag its name, a count and its components | Component tags |

Maya 2019 writes `"v"` count and points, `"vt"` count and u v, `"e"`
count and per edge 2 vertices and `"smooth"` or `"hard"`, then per face
`"face"`, `"l"` with an edge count and the edges, and `"lt"` with a count
and the UV indices of its one UV set. A mesh with no UV set has no `"vt"`
and no `"lt"`, and Maya 2022 and 2025 read it with no set. It has no words
for anything else. Maya 2020 and 2021 were not checked.

When Maya reads a mesh value from `.ma`, it sets the normals flag, makes
every colour set RGBA, gives no index list to a set with no values and loads
the pin blocks onto the sets in turn whatever set they name. A face with
holes is written as its loops in turn, while `"faces"` counts faces, and
Maya reads one loop per face. A probe face with a hole loads without the
hole and without UVs. Maya 2022 and 2025 saving these values from `.ma` to
`.mb` give the same bytes as py_maya_scene on the 14 probe meshes without
holes, and the three wrap meshes of a Maya 2019 production twin match in
both directions.

### NURBS curves and surfaces

`NRBC` (`-type "nurbsCurve"`): u32 degree, u32 spans, u32 form (0 open, 1
closed, 2 periodic), a rational byte, u32 dimension (2 or 3), a u32 knot
count and the knots as doubles, a u32 control point count and per point its
coordinates as doubles, plus the weight when rational. `.ma` writes the same
values in the same order, `yes` or `no` for the rational byte.

`NRBS` (`-type "nurbsSurface"`): u32 degree in u and in v, u32 spans in u
and in v, u32 form in u and in v, a rational byte, a u32 3, the u knots and
the v knots each after a u32 count, a u32 control point count and the
points, then a byte, `N` on untrimmed surfaces and `T` on trimmed ones.
`.ma` leaves out the spans and the 3. In every record the spans equal the
knot count minus twice the degree, plus one.

A trimmed surface's record goes on after the `T` with a u32 count of trim
faces, the regions the surface keeps. `.ma` writes each face as a
`tf[n]` statement (`-type "nurbsTrimface"`) right after `cc`, with
`setAttr -s <count> ".tf"` first when there are several. Both formats hold
the same values in the same order, `.ma` with no face count:

| Field | `.mb` |
|---|---|
| Flipped, `yes` after `reverseSurface` | byte |
| Boundary count, then per boundary | u32 |
| Kind, 0 for the outer boundary of the face, 1 for a hole | u32 |
| Edge count, then a number per edge, 0 in every probe | u32 each |
| Per edge, a count of curves in object space, then each curve | u32, curves as `NRBC` |
| A number, 0 or 0.001, then two, 0 or 1 and -1 | double, u32, int32 |
| A count of curves in the surface's UV space, then each curve | u32, curves as `NRBC` |
| A number, 1, then another, 0 or 0.001 | u32, double |

The meaning of the numbers is not known. `.ma` writes the points of every
trim curve in the scene's linear unit, the 2-dimensional ones in UV space
too, and the other numbers as they are. Maya writes trim faces only for
the `cc` of a `nurbsSurface` node. A trimmed surface value on any other
attribute loses its trims in Maya's own `.ma`. A shape with history holds
neither `cc` nor `tf`. `.mb` saved right after a `trim` or
`reverseSurface` with no history holds the surface from before it, until
something reads the shape, where `.ma` holds the new one. Checked on Maya
2022 and 2025 with holes, kept and dropped regions, two faces, an island
in a hole, a rational trim curve and a reversed surface, in metres. Maya's
`.ma` reopens to the same records, to the last bit of the unit change.

The values match the `.ma` twins for all 1623 curves and 67 untrimmed
surfaces of the fixture, probe and production twins.

A curve or a surface with component tags has them after these values, in the
same named `gtag` section as a mesh.

### Lattices (`LATT`)

`-type "lattice"`: three u16 division counts (s, t, u), then x, y, z and a
weight of 1 as doubles per point, with no point count. `.ma` writes the
divisions, the point count, then x, y, z per point.

### Plugin data values

The chunk of a plugin data value is tagged with the data type's id, as
`PLUG` lists it. Its bytes are what the plugin writes, so each type needs a
reader of its own. Measured on Yeti 2.2.10 grooms that Maya 2018 saved in
both formats:

- `pgYetiMayaData` holds a base64 XML text. `.ma` writes it as one string,
  `.mb` holds the same bytes with no ending null. Maya leaves flag bit `0x20`
  clear on every such chunk of the production `.mb` files.
- `pgYetiMayaStrandData` holds a groom's strands. `.ma` writes bare words, a
  format word, `PGYS10` so far, the groom's name and a channel count, then
  per channel its name, kind, flag, item count and numbers. Kind 0 holds
  whole numbers, 1 floats and 2 float triples. `.mb` holds the same in
  little-endian order, a string as a u32 length then its bytes, counts as
  u32, kinds, flags and whole numbers as i32, floats as float32. `.ma`
  spells floats like `%g`, with 6 significant digits, so it holds less than
  the `.mb`. Maya's own `.ma` is token for token the `%g` of its `.mb`
  floats, 29039 of 29039. Maya 2018 with Yeti loaded reads those words into
  the same float32 values a direct conversion writes. Yeti keeps channels by
  name, so a save may reorder them, and it drops `s` and `t` when the
  groom's mesh is not loaded.

Maya 2018 with Yeti 2.2.10 saving 8 production `.ma` grooms as `.mb` writes
the same `PLUG` chunk as a direct conversion, with the three data type ids,
and the same bytes for every other chunk of the Yeti nodes, 2321 of 2321.

### Component lists (`CMP#`)

`-type "componentList"`: a u32 entry count, then per entry a 4-byte
component tag, a u32 range count and per range a start and an end index for
each dimension of the component. `.ma` writes one string per range, so
`2 "e[0]" "e[2]"` is one `CMDE` entry with two ranges or two entries of one
range. A list Maya reads from `.ma` keeps one entry per string, order and
repeats included, when Maya 2018, 2022 or 2025 saves it again as `.mb`
(184 of 184 `ics` lists of production grooms, probe `polyExtrudeFace.ics`
and `gtagcmp`). Internal attributes are the exception, the node regroups
them: `groupParts.ic` holds one entry, and `mesh.gcl` groups faces in
increasing order but keeps vertices and unsorted lists one entry per range.
Maya 2022 and 2025 also drop a repeated range of `groupParts.ic` on load,
Maya 2018 keeps a repeated range of `mesh.gcl`. Conversion writes one entry
per string. Component tags in a `MESH` hold each tag sorted, without
repeats, in one entry, the tags sorted by name, while the `gtagcmp` records
keep the list as given. Conversion groups a tag's ranges of one component in
a row and keeps the order. A start of
`0xFFFFFFFF` is `*` (`cv[*][*]`), and its end holds the last index, which
`.ma` does not write. Maya 2025 loads the same members with that end set
to 0. Values and ranges match the `.ma` twins for all 2284 records of the
fixture, probe and production twins. An empty list is a count of 0 in `.mb`.
Maya 2022 writes it `0` in `.ma`, and in one production file with no count
at all (`-type "componentList" ;`).

| Tag | Component | Tag | Component |
|---|---|---|---|
| `CMDV` | `vtx[i]` | `CCCV` | curve `cv[i]` |
| `CMDE` | `e[i]` | `CCEP` | curve `ep[i]` |
| `CMDF` | `f[i]` | `CSCV` | surface `cv[u][v]` |
| `CMDM` | `map[i]` | `CSFC` | surface `sf[u][v]` |
| `MVFC` | `vtxFace[v][f]` | `CLAT` | lattice `pt[s][t][u]` |

Maya 2025 writes `vtxFace` lists to `.ma` but loads them back empty.

### Attribute aliases (`ATAL`)

`aliasAttr` names live in the `aal` attribute (`attributeAliasList`, added
with `addAttr -h true -dt "attributeAlias"`): a u32 string count, then alias
and attribute name pairs (`smile`, `weight[0]`). Maya 2025 writes `setAttr
".aal" -type "attributeAlias" 4 "smile" "weight[0]" "frown" "weight[1]"` in
`.ma`, Maya 2022 `{"smile","weight[0]","frown","weight[1]"}`.

### Added attributes (`ATTR`)

An `ATTR` chunk is one `addAttr`. Unlike value chunks it has no attribute
name and flag byte in front. It starts with a type code, 4 flag bytes, a
u32 child count and type blocks. Compounds, which have the compound flag,
have a u32 count and that many 4-byte value tags, the tag of the attribute's
own type first. `aTIM` has two blocks, every other code one.

| Type code | `addAttr` | Child count | Blocks |
|---|---|---|---|
| `aBOL`, `aBYT`, `aCHR`, `aSI1`, `aLI1`, `aFLT`, `aDBL`, `aAGL`, `aLNR`, `aAGF`, `aLNF`, `aENM` | `-at` `bool`, `byte`, `char`, `short`, `long`, `float`, `double`, `doubleAngle`, `doubleLinear`, `floatAngle`, `floatLinear`, `enum` | 1 | Zero |
| `aTIM` | `-at time` | 2 | `aTIM`, zero |
| `aMSG` | `-at message` | 1 | `aMSG` |
| `aMTX`, `aFMX` | `-at matrix`, `-at fltMatrix` | 1 | `MATR` |
| `aFL2`, `aDB2`, `aLI2`, `aSI2` | `-at float2`, `double2`, `long2`, `short2` | 2 | Count 4, then `FLT2`, `DBL2`, `LNG2`, `SRT2` |
| `aFL3`, `aDB3`, `aLI3`, `aSI3` | `-at float3`, `double3`, `long3`, `short3` | 3 | Count 4, then `FLT3`, `DBL3`, `LNG3`, `SRT3` |
| `aRTC`, `aSPM` | `-at reflectance`, `spectrum` | 3 | Count 5, then `RRGB` or `SRGB`, `FLT3`, `DBL3`, `SRT3`, `LNG3` |
| `aDB4` | `-at double4` | 4 | Count 1, then `DBL4` |
| `aCPD` | `-at compound` | Number of children | Count 1, then `CMPD` |
| `aTYP` | `-dt`. The block is the value tag, `STR `, `STR#`, `MATR`, `DBL#`, `I32#`, `I64#` (`Int64Array`), `MAT#` (`matrixArray`), `PNT#`, `VEC#`, `RRGB`, `SRGB`, `MESH`, `NRBC`, `CMP#` or `ATAL` | 1 | The value tag |

Then come `long\0short\0` and, in this order, the fields the flags announce.
The nice name, the parent name, the enum names of an `aENM` such as
`world:local:far=5`, a u32 (0 so far), the minimum and maximum, the soft minimum and
maximum, the categories as a u32 count and the names, and `DBLE` with the
default value, all numbers as doubles. These numbers are in internal units
in both formats, so `-dv 3` on a `doubleLinear` in a scene in metres is
3 cm. Maya drops the default of a time attribute. Numeric attributes always
have the default flag and a `DBLE`, 0 when `.ma` has no `-dv`. `.ma` also
writes `-min` and `-max` for `bool`, `byte`, `char` and `enum` attributes,
which `.mb` stores like any other limit. An enum added without `-en` has no
enum names and their flag is clear, `-min 1000 -max -1` in `.ma` in Maya
2022 and 2025.

| Byte | Bit | Meaning |
|---|---|---|
| 0 | `0x01` | `-usedAsProxy` (`-uap`) |
| 1 | `0x01` | `-usedAsFilename` |
| 1 | `0x02` | Categories follow, `-category` |
| 1 | `0x08` | Readable, clear for `-r false` |
| 1 | `0x10` | Writable, clear for `-w false` |
| 1 | `0x20` | Storable, clear for `-s false` |
| 1 | `0x40`, `0x80` | `-disconnectBehaviour`. Both for 2, the default that `.ma` leaves out, `0x80` alone for 0, `0x40` alone for 1 |
| 2 | `0x01` | `-indexMatters false` |
| 2 | `0x02` | Enum names follow |
| 2 | `0x04` | `-usedAsColor` |
| 2 | `0x08` | A soft minimum follows |
| 2 | `0x10` | A soft maximum follows |
| 2 | `0x20` | `-hidden` |
| 2 | `0x40` | `-keyable` |
| 2 | `0x80` | A nice name follows |
| 3 | `0x01` | `-multi` |
| 3 | `0x02` | A minimum follows |
| 3 | `0x04` | A maximum follows |
| 3 | `0x08` | A default value follows. `.ma` writes `-dv` only when it is not 0 |
| 3 | `0x10` | Set on compound parents (`aCPD`, `aDB3`, `aFL2`, `aRTC`...), the type blocks are a count and tags |
| 3 | `0x20` | A parent name follows, `-parent` |
| 3 | `0x40` | `-cachedInternally true` |
| 3 | `0x80` | `-internalSet` |

With these rules, all 15971 records of the fixture, probe and production
twins decode to their last byte and give back every flag and value of the
`.ma` twin's `addAttr` statement. The names of all 7.58M records of 849
production `.mb` files decode with these rules.

### Instances

A root `FOR8 PING` group holds one `PRNT` chunk per extra parent (`parent
-add` in `.ma`): a flag byte, the instanced node's absolute path, then the
extra parent (`\x02|hero|heroShape\0heroInstance\0`). An instanced node, and
every node below it, then has one DAG path per parent; connections name each
instance by its full path (`|copies|heroInstance|heroShape.iog`), never by
the short name, even when no other node shares it. No production `.mb` uses
instancing; 2774 `parent -add` statements appear in production `.ma` files.

### Selections and connections

- `SLCT` group: a `SLCT` chunk with the node name (`:time1`, no NUL), then
  attribute chunks, like `select -ne` followed by `setAttr` in `.ma`.
- `CWFL`: flag byte (`0x01` = `-na`, `0x02` = `-l on`, a locked
  connection), `source plug\0destination plug\0`.
  Plugs use the shortest unique node name: `grpA.tx`, `|grpB|cube.r`,
  `ns:target.t`.
- `RELA`: `kind\0node\0`, u32 count, then that many plugs.

### Trailer (`HEAD`)

`OBJN`, `INCL`, then `DATS` + `SMTD` (metadata, see below) and `BCSZ`, whose
u32 is the distance in bytes from the start of the trailer group to the `BCSZ`
chunk; `BCSZ` ends the file. Resizing `INCL` or `SMTD` changes that distance.
The trailer `OBJN` counts the nodes the file creates (`SLCT` groups
excluded). Maya 2025 loads the same scene with either value set to 0.

### How nodes are named

Measured by renaming nodes in Maya and saving:

- `CREA` parents, `CWFL` and `RELA` name a node by its short name when no
  other node of the file has it, else by its absolute DAG path, never a
  partial path: with `|root|a|b|leaf` and `|root|c|b|leaf` the file stores
  `|root|a|b|leaf.tx`, though `a|b|leaf` would be unique. (Maya's commands
  show the shortest unique partial path, `x|b|leaf.translateX`; the file does
  not.) After a rename Maya re-derives this for every node involved: a name
  that becomes ambiguous turns into a path, one that becomes unique turns
  back into a short name.
- Reference edits and the `externalContentTable` always name DAG nodes by
  absolute path, other nodes by name.
- A node under a shape, such as a curve drawn on a surface, is in the
  shape's underworld. Its path goes on after `->`:
  `-p "|a|planeShape"` for the curve, `-p "|a|planeShape->|curve1"` for
  its shape, `connectAttr "|a|planeShape->|curve1|curveShape1.ws"`, and
  `|ns:child|ns:planeShape->|ns:curve1` in reference edits. `.mb` stores
  the same names. Maya's commands show partial names such as
  `a|planeShape->|curve1` and `planeA->curve1Shape`, the last one leaving
  out the transform above the shape. Measured on Maya 2022 and 2025, with
  names shared by two planes and after renames.
- Default nodes keep the root namespace prefix (`:initialShadingGroup`), but
  a node under `persp` or `top` names its parent without it.
- `cmds.rename` on a transform also renames its shape children, the
  instanced ones too, whose name starts with the old name, or with the old
  name without its trailing digits. The new name takes the place of what
  starts the shape's name, and the shape's own trailing digits go. In the
  second case the new name's trailing digits go last. `boxShape3` under
  `box2` renamed `crate` becomes `crateShape`, `ballShape` under `ball1`
  renamed `x2` becomes `xShape2`, `boxShape` under `box` renamed `crate2`
  becomes `crate2Shape`, `boxShapeOrig1` becomes `crateShapeOrig`, and
  `boxShape` under `boxA` stays. Namespaces count as part of the name
  (`ns:boxShape` > `otherShape`). Child transforms and deeper nodes keep
  their names, and renaming a shape renames nothing else.
- `instance` makes a transform of the node's type under the node's parent,
  last, named like a copy (`hero1`, a taken `-name` numbered). It takes the
  node's values and added attributes, not its locks, connections or sets,
  and holds each child of the node as an extra parent. Each new path of an
  instanced node and of what is under it joins the sets the node is in,
  next to the others (`dagSetMembers[11]`). A shape instances its
  transform, an instance its first path. Made from the selection, the new
  transforms are selected, otherwise the selection stays. Maya lists the
  paths of an instanced node in the order of the DAG, before and after the
  file is read again, so `parent` and `reorder` can change which path comes
  first. `listRelatives -allDescendents` lists an instanced node once, by
  its first path. The copy of a node under a reference that is not loaded
  keeps the value its placeholder gives, and not the one a curve or a
  connection gives.
- `parent -addObject` gives a node one more parent and leaves its values as
  they are, with `-relative` or not. Maya names the node by its new path in
  its answer and selects it by that path. A shape named without `-shape`
  gives its transform the parent. Each new path joins the sets of its node,
  as with `instance`. `parent -removeObject` of the only path of a shape
  deletes the shape. `parent -noInvScale` leaves the `inverseScale`
  connection of a joint as it is, to its old parent or to none (measured in
  Maya 2022 and 2025).
- `lockNode -lockName` sets whether the name of a node is locked to the
  value of the flag, and locks or unlocks the node itself by `-lock`, on by
  default, so `lockNode -lockName true -lock false` locks the name and
  unlocks the node. `rename` then fails with "Cannot rename a node with a
  locked name.", checked before the lock of the node. Neither format stores
  a locked name, a node saved with one reads back with a free name.
- `ls -visible` leaves out a DAG node whose `visibility` is off or that is
  under such a node. `lodVisibility`, `template`, `overrideVisibility` and
  a hidden display layer leave it in, as do intermediate shapes, and nodes
  outside the DAG are all listed. `ls -dependencyNodes` lists every node.
  `ls -showNamespace` gives after each name its namespace with no colon,
  `:` for the root one, and cannot go with `-showType`. `ls -hilite` is
  empty and `ls -orderedSelection` is the selection in its order, which
  `-type` and the type flags keep, once a file is open.
- `listAttr` of a plug lists the attribute then those under it, named by
  the multis they are in. With `-multi` a multi gives one name per element
  it has, with its index, and an element with an alias goes by the alias,
  also with `-shortNames`. With no `-multi` a multi goes by its name alone.
  `[*]` names a multi as no index does. `listAttr -multi -string` on a node
  gives the elements of the multis the pattern matches.
- `listAttr -visible` leaves out hidden attributes. `-settable` leaves no
  added attribute out, locked or connected. It goes by a flag Maya keeps
  with each attribute and tells in no other query: most message
  attributes lack it (`message`, `borderConnections`), and a few others
  (`instObjGroups`, `dagSetMembers`, the `apply` of animation curves),
  while outputs Maya computes have it (`boundingBox`, `worldMatrix`). The
  flag was dumped for a new node of each type in Maya 2022 and 2025.
  `attributeQuery -range` gives the minimum then the maximum and fails
  with "Can only query -range for attributes with both a min and a max
  value." without both, `-enum` tells an enum, `-numberOfChildren` gives
  the count of a compound in a list and nothing for another attribute.
  `getAttr -silent` answers and fails as with no flag.
- In a batch session `undoInfo -query -undoName` and `-redoName` are empty
  texts, and `-undoQueueEmpty` is true until a command edits the scene.
  `about -apiVersion` holds the update of the Maya running (20250301),
  which files do not tell.
- `addAttr -proxy` makes an attribute with the type, default, limits and
  enum names of the plug named, those of its node type too, flagged `-uap`, keyable unless told
  otherwise, and connects that plug to it. `getAttr -keyable` of the proxy
  follows the plug named, `setAttr` on it sets that plug within its limits,
  and a plug with no such attribute fails with "The transform 'shown' has
  no 'nope' attribute.". A proxy of a compound gets children named after
  it and the child, which Maya then fails to read back from its own `.ma`
  ("Cannot set as proxy attribute multi attribute"). `getAttr -settable`
  follows the plug named too, false when that plug is connected. Maya
  2022 answers `getAttr -keyable` from the proxy's own flag. Given
  several nodes, only those that take the attribute get the proxy and its
  connection.
- A proxy and the plug it stands for share one lock, which Maya writes on
  that plug. Locking either locks both, and `setAttr`, `setKeyframe`,
  `deleteAttr` and `listAttr -locked` take the proxy for locked. From
  Maya 2023 on they also share whether they are keyable and in the
  channel box, Maya 2022 keeps those for each.
- Maya keeps whether an attribute a node was given is keyable in its
  `addAttr`. `setAttr -keyable` off takes the `-k true` out of it.
- When a transform is renamed or duplicated, Maya renames its shapes in
  turn, and a shape whose new name a child of the transform already has
  takes the next free number: `ctlShape5`, `ctlShape9` and `ctlOther`
  under `ctl` renamed `arm` become `armShape`, `armShape1` and `armOther`,
  and a duplicate of `ball1` with `ballShape1` and `ball1Other` holds
  `ballShape2` and `ball2Other`. `spaceLocator`, `polyCube`, `polyPlane`,
  `polySphere` and `circle` name the shape of a transform they are given a
  name for with that name and `Shape`, digits included (`loc1Shape`).
  `camera -name cam6` makes `cam1` and `cam6Shape1` and selects `cam1`.
- A namespace named with no leading colon is in the current namespace, for
  `-setNamespace`, `-exists`, `-rename` and `-removeNamespace`. The new
  name of `-rename` is in the current namespace too, or under `-parent`,
  and one that exists fails with "Cannot rename: the destination namespace
  name already exists.". `-mergeNamespaceWithRoot` and
  `-mergeNamespaceWithParent` give a node whose name is taken the next free
  number (`ns:cube` becomes `cube1`).
- `delete -constructionHistory` of a transform deletes the history of every
  shape under it, at any depth. `cutKey -clear` answers 0 in a batch
  session, whatever it cut.
- The history of a shape is what makes its geometry. `delete
  -constructionHistory` leaves the other connections into it alone, the
  curve of its visibility or its display layer.
- `delete -constructionHistory` leaves the shape of a primitive exactly
  as the primitive made with no history has it: a mesh with its points,
  UVs and component tags, a curve with its `tweak` off. The creator node
  goes, unless it makes another shape. `delete` of the creator node
  itself, or a `disconnectAttr` of what it gives the shape, leaves the mesh
  without the component tags. `duplicate` of a
  shape with history gives the copy what the history makes and no
  history, with the component tags in Maya 2025 and without them in Maya
  2022, and the original keeps its own. The `axis` of a creator and the
  `normal` of a circle are lengths, 10 for the y axis in a scene in
  millimetres.
- `parent` that keeps a node's place sets the numbers that are free and
  leaves a connected one to what drives it.
- `setKeyframe -time` takes several times and keys each, answering how many
  keys it set. `bakeResults -time` given text fails with "Invalid arguments
  for flag 'time'.  Expected (time, [time]), got str".
- `skinPercent -transformValue` and `blendShape -edit -weight` take one pair
  or a list of pairs. `renameAttr` turns a space of the new name into `_`
  and fails with "Give an old attribute name and a new attribute name." for
  a name with a dot or a leading digit.
- A bind makes each node above its joints a member of the bind pose, before
  the joints: a transform with its matrix stored in `worldMatrix`, a joint
  with its `bindPose` connected there. `createDisplayLayer` of a name no
  node has fails and leaves no layer.
- `expression` stores its text with each attribute named in it replaced by an
  element of its inputs (`.I[0]`) or outputs (`.O[0]`), blanks around the text
  dropped. An attribute written anywhere, also with `+=` or `++`, is an output
  everywhere. Indices go in the order Maya meets attributes, the value of an
  assignment before what it is assigned to (`a.x = a.z; a.y = 1; a.z = 2;` makes
  `a.z` the first output). Bare names are the attributes of `-object`, whose
  `message` goes into `objectMsg`. Maya connects each input, each output and
  `time1.outTime` into `time` at its first use, `time` and `frame` counting
  where they are. A call to `rand` or `gauss`, a MEL command in backquotes and a
  blank text connect the time last. Angles, and lengths in other units than
  centimetres, go through a `unitConversion` node, angles only with
  `-unitConversion angularOnly`, none with `none` (`unitOption` 2 and 1).
  `-query -string` gives the text back with the plugs connected, long attribute
  names and elements with their indices. Errors name each place the text names a
  plug that is wrong, twice for `+=`: "Attribute already controlled by an
  expression, keyframe, or other connection" for a plug something drives,
  "Attributes must be of float, integer, or boolean types" for a compound,
  "Attribute not found or variable missing '$'" and "More than one attribute
  name matches" for names, and a locked plug fails its connection. A name ending
  in `#` is numbered, a namespace the scene lacks goes.
- Expressions store direct attribute references compiled (`.O[0] = time *
  2;`, the names live in the connections); names inside MEL commands
  (`getAttr box.ty`) stay as text, and Maya does not update them on rename.
  Neither does it update string attributes holding a node name.

### externalContentTable

The trailer `DATS` declares the columns (`node`, `key`, `upath`, `upathcrc`,
`rpath`, `roles`); `SMTD` is `\0raw\0`, the metadata text, `\0`. The text is
the same in `.ma` (`dataStructure` + `applyMetadata -fmt "raw" -v "..."`):
a channel, a stream, then per row an index line and a values line,
`"node" "fileTextureName" "P:/a.exr" 2550333794 "" "sourceImages"`.

- `node`: absolute DAG path or name; a reference's row names its reference
  node, with an empty key and role `FileRef`.
- `upathcrc`: zlib CRC-32 of the path in the system code page (1252 here),
  even in `.mb`, whose text is UTF-8.
- `rpath`: the resolved path when the file exists, else empty.
- Maya rewrites the rows when a node is renamed or a path changes, and
  accepts a stale table on open.

## Maya ASCII (`.ma`)

A MEL script, in the code page named by its `//Codeset:` comment (1252 for
every production file), with LF or CRLF line endings (CRLF in 1005 of the
3301 non-empty production files, Maya 2016 to 2022). Statements in order:
`file -rdi` / `file -r` per reference, `requires`, `currentUnit`, `fileInfo`,
then `createNode` blocks, `select -ne` blocks for default nodes,
`connectAttr` / `relationship` / `parent -add` (instances), and an optional
`dataStructure` + `applyMetadata` pair, then a `// End of` comment. Some
production files lack the header comments, and some are empty. 3300 of the
3305 production `.ma` files split into `;`-terminated statements and join back
byte for byte; the other 5 hold `.mb` chunks partway through. Split this way,
the first statement carries the header comments in front of it, which a
reader must skip before reading its words (`requires maya "2022"` when the
file has no reference).

- A node is `createNode <type> [-s] -n "name" [-p "parent"]`, followed by its
  own statements: `rename -uid "<UUID>"`, `setAttr`, `addAttr`, `lockNode`.
  The parent is named like in `.mb` (short name, else absolute path).
- `setAttr ".attr" [-type "<type>"] values`: the attribute is the first
  string; strings use `-type "string"`, string arrays `-type "stringArray"`
  with a count, reference edits `-type "dataReferenceEdits"`.
- References: `file -rdi <depth> -ns "ns" [-dr 1] -rfn "RN" [-op "..."] -typ
  "<type>" "path"` at every depth, and `file -r` for the top level. A
  reference made without a namespace has `-dns -rpr "prefix"` for `-ns`. The
  kinds of nodes it shares follow `-op`, `-shd "displayLayers"` once per
  kind, and `-srf` stands for a shared reference file. `-typ`
  must match the file: a `.ma` path with `-typ "mayaBinary"` loads nothing,
  silently (the reference still reports loaded). The same holds for the file
  type string of `.mb` `FRDI`/`FREF`.
- `dataReferenceEdits`: the owner, then every group of both sections in one
  list (`"node" count` and the edits), with no section counts. The first
  section names every reference node of the hierarchy once, so the second
  starts with the first node named again. With no node named twice the
  first section ends with the owner's own group. The owner is not always
  last in the first section (fixture `refs_nested`). Edit arguments are MEL
  inside a MEL string, so escaped twice. Maya
  2018 to 2022 write the node of an addAttr edit as a bare word
  (`1 |grp|ns:node "note" "note" ...`), Maya 2024 and 2025 quote it.
- Long string literals are split into MEL concatenations across lines:
  `"part"` then `+ "part"` on the next line, and inside reference edits
  within parentheses, `("part" + "part")`. A reader must join them; a single
  long literal is just as valid when writing.
- `parent -s -nc -r -add "child" "parent"` (also spelled with long flags,
  `-shape -noConnections -relative -addObject`) adds a parent: instancing.
- `applyMetadata -fmt "raw" -v "<text>"` holds the externalContentTable text.
- Maya writes short flags, but 8 production files, written by scripts, use
  long ones throughout (`createNode transform -name "ALL" -parent "rig"`,
  `rename -uuid`, `select -noExpand`, `connectAttr -nextAvailable`). A reader
  must accept both spellings of every flag it reads. No production file puts
  `createNode` flags before the type or spells `setAttr -type` short.
- Opening a `.ma`, Maya keeps its own node (and UUID) for the nodes every
  scene starts with (`lightLinker1`, `layerManager`, `renderLayerManager`),
  though the file stores a UUID for them. Nodes with no `rename -uid`
  statement get new UUIDs.

## Converting between the formats

Maya-made twins pair up one to one. Every node exists in both files, and
every typed `setAttr` has one chunk, but for the differences listed under
Attributes across records, Meshes and NURBS curves and surfaces. This holds
on the fixtures, on probe scenes saved by Maya 2022 and 2025, and on 13
production files (52k nodes, 266k `setAttr`) that Maya 2022 saved in both
formats. Opening the two twins of each probe scene in Maya 2022 and 2025
gives the same values, geometry and added attributes, but for these losses
in Maya's own conversion:

- Maya refuses to save a file in the other format while it holds nodes of a
  plugin it has not loaded ("File contains unknown nodes or data").
- `vtxFace` component lists, and pinned UVs of a UV set that follows a set
  without pins, are lost (see above).
- `groupId` values and the UUIDs of the default nodes change on load in
  both formats.
- Empty `TdataCompound` values (placeholders `phl[i]` of reference nodes)
  and empty `newParticles` values (`MASH_Distribute.savedData`) are left out
  of both formats when Maya 2022 saves a file that has them.

Generic attributes, such as the placeholders `phl[i]` of reference nodes or
the held value `h` of a `mute` node, hold a double in internal units in both
formats. A muted rotate of 45 degrees holds 0.785 in `.ma` too.
`nodeGraphEditorInfo` keeps its view rectangles as one record per child in
`.mb` (`tgi[0].xl`, `tgi[0].yl`) and as one `double2` in `.ma`.

## What Maya adds to a file

A scene Maya has opened holds more than its file. `Scene.cmds` adds what
follows to answer like Maya.

- **Default nodes.** Every scene has 35 nodes Maya creates itself, 36 in
  Maya 2022 to 2025 with `standardSurface1` after `lambert1` (measured on
  Maya 2019, 2022, 2024 and 2025). `ls` lists them first, in a fixed order
  (`time1`, `sequenceManager1`, `hardwareRenderingGlobals`...), then the nodes
  of the file in file order. A file names a default node only where it sets
  one of its attributes (`select -ne`, `SLCT`).
- **Their connections** are not stored. Maya 2019 makes 15 (`lambert1.outColor`
  to the two initial shading groups, each shader to `defaultShaderList1`...).
  Maya 2022 adds `standardSurface1.message` to `defaultShaderList1.shaders[1]`,
  and in Maya 2024 and 2025 `standardSurface1.outColor` replaces
  `lambert1.outColor` as the surface shader of `initialShadingGroup` and
  `initialParticleSE`.
- **Light links** are `relationship` statements (`RELA`), which Maya holds as
  connections to the light linker: the object's `message` to
  `link[n].object` and the light's to `link[n].light`, or to
  `shadowLink[n].shadowObject` and `shadowLight`, `n` being the first free
  element.
- **`connectAttr -nextAvailable`** takes the element after the highest one
  taken in its destination, whatever elements are free below. An element
  disconnected at the end is free again.
- **Plugins.** A plugin a file requires adds its own default nodes when it
  loads (Arnold's `defaultArnoldRenderOptions`, `defaultArnoldFilter`,
  `defaultArnoldDriver` and `defaultArnoldDisplayDriver`), and stays loaded
  for the files opened after it in the session.
- **Hidden nodes.** `ls` with a wildcard finds nodes a plain `ls` leaves out
  (`partitionFilter`, `DefaultAllLightsFilter1`, `selectionListOperator1`...).
  They come with Maya's session, no file holds them.

### How commands name and order nodes

Measured on Maya 2022 and 2025 (`scripts/mayapy/dump_commands.py`).

- A command names a node by the shortest end of its path that no other node
  shares (`a|b|leaf`), by the whole path when every end is shared (`|cube`
  next to `|grp|cube`). A node under a shape goes by the shape, then by its
  own name when no other node has it (`soloShape->soloCurveShape`), else by
  its whole path under the shape (`a|planeShape->|curve1`).
- `listRelatives` gives bare names unless `-path` or `-fullPath` is set, even
  when several nodes share them. `-allDescendents` lists each node once
  whatever is asked, the other flags repeat what several nodes asked have.
  With a set among them each member counts once, and so does a shape with
  components in it, which is their parent.
- `ls` orders names with their digits read as numbers, `above2` before
  `above10`, and `driven0_parentConstraint1` between `driven0` and
  `driven1`. A zero before a number is a number of its own, `above010`
  comes before `above1`.
- A name that is taken gets the number after the highest one that follows
  it in a name, whatever comes after that number and whatever numbers are
  free below. `twig`, `twig1` and `twig5` make the next one `twig6`, also
  when `twig2` is what was asked, and `twig9_end` makes it `twig10`. The
  number with the fewest zeros in front wins over a higher one, `leaf007`
  next to `leaf02` makes `leaf03`. A name that ends with zeros alone
  (`leaf0`, `leaf00`) counts when there are no others. A `#` at the end of a
  name takes the next number too, 1 for a name no node has. Names in a
  namespace are numbered apart.
- The shape of a primitive goes by its transform, but when the name was taken
  and is in a namespace by the name asked, `ns:leaf1` holds `ns:leafShape`. A
  locator does so with a current namespace or a name that starts with a
  colon. A camera always gets a number. `leaf3` makes the transform `leaf`
  with the next number and the shape `leaf3Shape1`, and `:leaf` starts at
  `leaf1` and `leafShape1`, higher numbers in use or not.
- Commands take patterns (`q?`, `*.tx`). A pattern of nodes gives them by
  name, one of plugs or components in the reverse order, those of the nodes
  that have the attribute. `ls` with a pattern among its words gives plugs
  by their long names. A command that takes one plug, as `connectAttr`,
  takes the first one a pattern gives.
- `getAttr` of several plugs gives their values one after the other, and
  raises `RuntimeError` "Cannot evaluate more than one attribute." when
  they are not the same attribute of the node type. `setAttr` shares its
  numbers out in the order of the plugs, passes over one number too many,
  raises `RuntimeError` for more or for too few, and sets nothing when one
  of the plugs is locked.
- `listRelatives`, `nodeType`, `objectType` and `objExists` take a plug or
  a component for its node. A component named by a transform, `ball.f[2]`,
  is of its shapes, and `listRelatives -parent` gives the shape for one.
  Selected components of one shape count once for `listRelatives` when they
  follow each other, given ones count each.
- `ls` with a name, a pattern or a type lists by name, the newest first among
  the nodes of one name. A pattern of several levels (`*|*Shape`) sorts by
  the names of each level, and several types come type after type. A
  wildcard stays within one name, it crosses neither `|` nor a namespace.
- `ls -dagObjects` goes down the hierarchy in file order and stops at shapes.
  It names an instanced node by its first path, whichever parent led to it.
  `listRelatives -allDescendents` lists the deepest first, and goes under a
  shape only when the shape itself is asked.
- `listConnections` names a shape by its transform unless `-shapes` or
  `-plugs` is set. A node answers for all its plugs and a multi for its
  elements, but a compound not for its children. Components answer for the
  points they are made of, `box.f[0]` for a connection into `boxShape.pnts[2]`
  and `wire.cv[0]` for one into `wireShape.controlPoints[0]`.
- An attribute with one element per instance (`instObjGroups`, `worldMatrix`)
  is written without index in files. The path that names the node tells the
  element, and `connectionInfo` answers with the first path and the index
  (`hero|heroShape.instObjGroups[1]`).
- A missing node raises `ValueError` ("No object matches name") in most
  commands, `RuntimeError` in `nodeType`. `ls` gives an empty list and
  `objExists` false. A name Maya cannot read, with a space or a digit
  first, raises `TypeError` ("Object x is invalid") in most commands, a
  syntax error `RuntimeError` in `ls`, "Invalid object name" in `setAttr`
  and "cannot be found" in `connectAttr`, and `ValueError` ("Invalid path
  'x'.") in Maya 2022 for the commands that take nodes of the DAG, `delete`,
  `parent`, `group`, `hide`, `select` or `sets`, while `objExists` gives false.
  The attribute of a plug counts as well (`a.1x`). A
  node found by a name several nodes share comes first once renamed. Of
  the nodes a plug name shares, Maya takes the one that has the
  attribute, `getAttr` gives the value of each when several do, and a
  pattern in `listConnections` stands for each node it matches. A file
  read again lists an instance among the children of its parent where
  the file adds it, right after the node before it.
- A lambert inherits `shadingDependNode` in Maya 2019 and 2022 and
  `paintableShadingDependNode` in Maya 2024 and 2025. `standardSurface`,
  `blendShape` and `polyRetopo` changed parent between versions too.
- `ls` takes plugs and components, the node first by its shortest name, or
  its path with `-long`. A plug comes by its long name, `box.tx` gives
  `box.translateX` and `box.i` gives `boxShape.inMesh`, without the index 0
  of an attribute with one element per instance. `-objectsOnly` gives the
  node of a plug and the shape of a component, `block.f[0:2]` gives
  `blockShape`, and Maya 2025 gives a node it finds twice once where Maya
  2022 gives it each time. `-flatten` splits a range of components,
  `block.f[0:2]` into `block.f[0]`, `block.f[1]` and `block.f[2]`. A plug or
  a component no node has gives nothing, while `select`, `filterExpand` and
  `xform` raise `ValueError`.
- A component is named by its transform with the range it stands for,
  `boxShape.vtx[*]` gives `box.vtx[0:7]`, and a number too high stands for
  the last one. The components of an intermediate shape are named by the
  shape, or by its transform when that has no other shape, and only the
  shape finds them. `pt`, `pnts` and `cp` of a mesh are
  its `vtx`, `cp` of a curve or a surface its `cv`. One number for a surface
  or a lattice counts through all its points, `sheet.cv[5]` gives
  `sheet.cv[1][1]` when it has four points in V, and `cage.pt[1]` gives
  `cage.pt[1][0][0]`, S first.
- `ls` keeps the names in the order given and does not merge them. `select`
  merges the components of one kind on one shape when they follow each
  other, in ascending order for components with one index. Those with
  several indices keep the order they were picked in and are grouped along
  one direction then the next, V then U for a surface, S, T, then U for a
  lattice.
- `polyEvaluate` of a component counts the whole mesh, and
  `-vertexComponent` and the other flags like it count what is selected.
  With no name given, each object selected counts, and the components of a
  mesh selected in a row count once more for it, so `box.vtx[4:7]` then
  `box` gives 16 `-vertex` and 8 `-vertexComponent` for a cube.
- An empty mesh has no components, their names find nothing. Its counts are
  0, `polyUVSet -allUVSetsIndices` gives nothing, `exactWorldBoundingBox`
  the box of no point and `objectCenter` 0, 0, 0.
- `ls -uuid` gives the UUIDs the file stores, and a UUID given to `ls`
  names its node. A UUID no node has is read as a name Maya cannot parse,
  a `RuntimeError`. Maya draws the UUID of a node the file does not create,
  as a default node or the foster parent of a reference, each session.
- `ls -recursive` also finds a name in every namespace, the nodes of the
  root namespace first, then those of each namespace. `ls -references`
  lists the reference nodes, as `ls -type reference` does. `ls
  -shortNames` gives what `ls` gives.
- `objectType` gives the type of a node, `-isType` whether it is of that
  very type, `-isAType` whether it is of that type or inherits it. An
  unknown type gives false, a missing node a `RuntimeError`.
- The selection is empty once a file is open, Maya does not save it.
  `select` keeps the order names come in. `-add` puts a selected name
  last, `-deselect`, `-toggle`, `-clear` and `-replace` do what they say,
  and `select` with no name changes nothing, but with `-toggle` or
  `-deselect`, or an empty list that replaces, it leaves nothing selected.
  Of several of these flags `-replace` counts first, then `-toggle`,
  `-deselect` and `-add`. A name added goes after what
  is selected, a component already selected too. `-toggle` goes through the
  names one by one. A set stands for its members unless `-noExpand`. They
  come after everything the command names, in an order that differs between
  Maya versions. `-hierarchy` adds what is under a node and `-allDagObjects`
  gives the file's top DAG nodes but the startup cameras. A pattern also
  finds the nodes Maya hides from `ls`.
- `rotatePivot` and `scalePivot`, or `rp` and `sp`, name pivots. `xform
  -query -translation` gives the place of one in the world with
  `-worldSpace`, in the node's own space without. `move` puts the pivot
  there and the pivot translations keep the node where it is. `move` leaves
  other plugs alone.
- `createNode`, `shadingNode` and `parent` select what they make or move,
  `createNode -skipSelect` does not. A deleted node leaves the selection,
  a renamed one stays. Given no node, `delete`, `parent`, `lockNode`,
  `addAttr`, `sets`, `listRelatives`, `listConnections`, `listAttr` and
  `lockNode -query` take the selection, `rename` given one name renames
  the node selected first and `parent` given one node puts it under the
  node selected last. `nodeType` given no node gives `None`.
- A command that makes a node from a `-name` makes the name legal first,
  as `createNode` does (`a|b` gives `a_b`, `1lead` gives `lead`, `my name`
  gives `my_name`). The deformer commands (`blendShape`, `cluster`,
  `deltaMush`, `lattice`, `skinCluster`) instead raise `RuntimeError`
  "Invalid deformer name was specified." for a path or a digit first.
- A name with a namespace the scene lacks keeps it for `createNode`,
  `shadingNode`, `spaceLocator`, `group`, `camera` and the primitives
  (`polyCube`, `polyPlane`, `polySphere`, `circle`). `joint`, `curve`,
  `sets`, `createDisplayLayer`, `animLayer`, `ikHandle`, `expression`,
  the constraints and the deformers leave the namespace out.
- A DAG node keeps a name that only a node under another parent has,
  and the command answers it by a path (`|inner`, `b|inner` for a
  constraint). A name a sibling has, and for a node outside the DAG a
  name any node has, gets the next free number.
- A primitive made with history lists its creator node before its
  transform and shape in `ls` (`polyCube1`, `pCube1`, `pCubeShape1`).
- `instance -name` of a name a sibling has gives the next free number
  from the name (`box` gives `box1`), `duplicate -name` also skips the
  name the copy had first (`box` gives `box2`).

### What commands check first

Measured in Maya 2022 and 2025 by asking the conditions Maya's messages tell
of, command by command. The error types and texts of both versions are
compared by the replay of `<scene>.edits.json`.

- The values of flags are read before the command runs, and one of a wrong
  type raises `TypeError` "Invalid arguments for flag 'time'.  Expected
  string, got int", two spaces after the point. Several values asked at once
  read `( float, float )`, a range `(time, [time])`, and what was given is
  told by its types, `[ str, int ]` for a list. A flag with no argument takes
  any number and is on when that is not 0. Given anything else it raises "Flag
  'lock' must be passed a boolean argument", with " when query flag is set"
  for a flag that takes a value otherwise.
- A number is taken for a text, `None` for a text too, and a text with a unit
  for a length, an angle or a time (`"5cm"`, `"1sec"`). A number with
  decimals is cut to a whole one for a whole number. A flag that can be used
  several times takes one value or a list of them, and an empty list is the
  same as no flag. A range is a tuple of one or two numbers, or a text
  (`"1:5"`, `"5:"`), and only a range of times may hold `None`.
- A query asks for a flag that takes one argument whatever its value,
  `playbackOptions(query=True, minTime=False)` answers the start. A flag that
  takes none or several (`xform -translation`) is not asked for when it is off.
- Then each object must be there, "No object matches name: x" (`ValueError`),
  before anything is changed. `None` among the objects is passed over. A
  command that needs one and gets none raises `TypeError`, "Error retrieving
  default arguments" with nothing named and nothing selected, "Not enough
  objects for this command (expected at least 1)." for an empty list. `move`,
  `rotate`, `scale`, `xform` and a few others take the selection for an empty
  list. With `-query` or `-edit` nothing is asked for here, the command raises
  its own error.
- `exactWorldBoundingBox`, `instance`, `makeIdentity`, `objectCenter`,
  `parent`, `reorder` and `transformLimits` take the DAG nodes selected, with
  their components and pivots, and pass over the plugs and the other nodes.
  With none of them selected they raise "Error retrieving default arguments",
  and so do `objectCenter` and `transformLimits` with several, the components
  of a shape counting once.
- `move`, `rotate` and `scale` take three numbers at most before the names.
  The first go to the axes asked, `move(5, "box", moveY=True)`, and with none
  asked to x, y and z in turn. The ones left out are 0, or 1 for `scale`. A
  text with a unit counts as a number.
- A name several nodes have is an error for most commands ("More than one
  object matches name"). A plug several nodes of one name have stands for
  each of them in `getAttr`, `setAttr`, `deleteAttr` and the key commands.
  `setAttr` shares the numbers it is given out among them, the last node of
  the scene first.
- An attribute a transform lacks and its shape has is the shape's,
  `box.visibleInShadows`, when one shape has it, those shown before the
  intermediate ones.
- A set given to `group`, `exactWorldBoundingBox` or a key command
  stands for its members, components too, which come after the other objects.
  `objectCenter` takes the first member.
- An error about the value of a flag names the flag as it was given, by its
  short name too. `edit` and `query` have an error of their own, "Argument to
  query flag must be a boolean".
- `connectionInfo`, `attributeQuery` and `isConnected` count their objects
  before they look at the flags, "Not enough objects for this command
  (expected at least 1)." and "Too many objects or values.", both `TypeError`.
  `objExists` with nothing raises "Too few arguments given.".
- `rename`, `reorder` and `duplicate` take no components, and `duplicate` and
  `reorder` pass over them when a node is named too.
- What a command says and what it raises differ. Maya prints a warning and
  goes on for a limit it drops, a locked node it skips or a node it already
  holds, and raises "Command x failed. Open Script Editor for details." or
  "Maya command error" when it told the reason before.

### What commands answer about attributes

- `attributeQuery` answers one thing. Of several flags it takes the first of
  `-listEnum`, `-numberOfChildren`, the short, long, nice and type names,
  `-listDefault`, a limit, and only the flags that answer yes or no can be
  asked together, which then have to hold all. Two of `-listParent`,
  `-listChildren` and `-listSiblings` raise "ls|lc|lp flags cannot be
  combined.", a value next to anything else "Only boolean flags can be
  combined.", no flag "No information was requested.". `-type` asks a node
  type, of which an attribute that `addAttr` gave a node of the scene does not
  exist.
- The nice name of an attribute of a node type is its long name with a
  capital first and a space after each small letter another character
  follows, `translateX` gives `Translate X`. A few types have names of their
  own, `keepBorder` of a `polyReduce` is `Preserve Borders`. An underscore of
  an added attribute ends a word too and is dropped.
- `getAttr` passes over the nodes named among plugs, and `-type` wins over its
  other flags. `listAttr` with both `-locked` and `-unlocked` filters by
  neither.
- `deleteAttr -attribute` given no node takes the selection, `camera` never
  does.
- The filters of `listAttr` add up, but `-scalar`, `-array` and
  `-scalarAndArray`, of which one is enough. `-settable`, `-connectable`,
  `-read` and `-write` go by what the type declares, whatever locks or drives
  the plug. `-array` lists the multis, and arrays of numbers and vectors an
  `addAttr` made. A compound is listed when it passes, or when one of its
  children does for a filter that is not about the compound.
- `connectionInfo` takes exactly one flag. `-isSource` and `-isDestination`
  are true for a child of a connected compound, `-isExactSource` and
  `-isExactDestination` for the connected plug alone, and `-getExactSource`
  and `-getExactDestination` name that one. `-getLockedAncestor` names the
  closest plug that holds the lock, the plug itself first.

- `listAttr` lists the attributes of the parent types first, each type in
  the order its class declares them. The class of a type lists late
  additions to a parent type last (`hiddenInOutliner` on a transform), so
  the order of a node is the chain of each type's own attributes
  (`scripts/mayapy/dump_type_details.py`).
- An attribute of the elements of a multi goes by the multis it is in
  (`uvSet.uvSetPoints.uvSetPointsU`), a child of a plain compound by its own
  name (`boundingBoxMinX`).
- A plugin can add attributes to Maya's own node types. Arnold adds some to
  21 types in Maya 2022 (`aiUserOptions` on cameras). They exist once the
  plugin is loaded, so a file that does not require it has none.
- Two attributes of one type may share a long name. With Arnold loaded a
  mesh has `colors.colorR` (`clrr`) and Arnold's `color.colorR` (`scr`).
  Short names stay unique.
- Some long names changed between versions. The target of a `blendMatrix`
  has `useRotate` in Maya 2022 and `rotateWeight` in Maya 2025, both `rot`.
  Each version finds its own names only, and files store the short ones.
- `attributeQuery -keyable` and `-channelBox` give the state the attribute
  is declared with, `getAttr -keyable` and `listAttr -keyable` the state of
  the plug. The hard limits of an enum are its first and last fields.
  `-listDefault` is in the scene's units.
- `getAttr` on a connected plug gives the value of the plug that drives
  it, child by child when a parent is connected. Maya puts a
  `unitConversion` node between two plugs of different units, which gets
  the source in centimetres or radians and multiplies it by its
  `conversionFactor`. A message attribute has no value ("Message attributes
  have no data values").
- `time1.outTime` holds the time the file was saved at, which Maya opens
  it at. An animation curve over time with no connected input gives the
  value of the key at that time, of its first key before it and of its last
  key after it when `preInfinity` and `postInfinity` are 0, constant.
- The layer managers store the id of every layer but 0
  (`setAttr -s 4 ".dli[1:3]" 1 2 3`), so an element of `displayLayerId` or
  `renderLayerId` the file does not set holds 0.
- The outputs of shaders are computed outside a render too. The `outColor`
  of a `lambert` with an incandescence gives it, a `standardSurface` its
  emission. A `groupId` gets its `groupId` when the file loads (104 in one
  session, 101 in another), no file holds it.
- A matrix attribute (`addAttr -at matrix`) with no stored value gives the
  identity, matrix data (`-dt matrix`) gives nothing.
- `getAttr -asString` gives the name of an enum value. Enum names are
  stored as `addAttr -enumName` takes them (`low:mid=5:high`), and
  `attributeQuery -listEnum` gives that text.
- `attributeQuery -minimum`, `-maximum`, `-softMin`, `-softMax` answer in
  the scene's units. `addAttr -min 0.5` on a `doubleLinear` is read in
  centimetres whatever the unit, so a scene in metres answers `0.005`. A
  compound has a limit when every child has it, and gives the one of each
  child (`[0.0, 0.0]` and `[1.0, 1.0]` for two booleans).
- `attributeQuery` in Maya 2025 takes a name with its parents when each is
  the parent of the next (`lightDataArray.lightDirection`). It does not
  know the name `listAttr` gives an attribute two levels under a multi
  (`lightDataArray.lightDirectionX`). Maya 2022 takes no name with a parent.
- The name of a plug may skip attributes above it (`a.mc[0].mcD` for
  `a.mc[0].mcN.mcD`), but no multi, each of which needs its index, and each
  attribute named has to be under the one before. Commands answer with the
  names of the multis on the way and of the plug itself, and a curve made on
  it is named the same way (`a_mc_0__mcD`).
- The filters of `listAttr`, as `-keyable` or `-locked`, list a child of a
  multi as soon as it has the flag in one element.
- `getAttr -settable` is false for a locked plug and for a connected one,
  and stays true when an animation curve drives the plug.
- `getAttr` gives the numbers of a compound as one tuple in a list
  (`[(1.0, 2.0, 3.0)]`), and raises `ValueError` for an attribute of the
  elements of a multi with no element named (`uvSet.uvSetName`). A compound
  with a type of its own (`double3`, `long2`) keeps whole numbers whole.
  Any other compound gives one number per child, the value of a number,
  0 for a message and for a multi. They come as whole numbers when every
  child holds one (`long`, `short`, `byte`, `char`, `enum`), as booleans
  when every child is one, as decimals otherwise. A child that is a
  string, a matrix, an array or another compound raises `RuntimeError`
  ("The attribute is compound with mixed type elements.").
- A multi named with no index gives one decimal per element it has, those
  the file sets or connects (`[(1.0, 2.0)]`, `[()]` with none). Elements
  that are not numbers raise the same error. A multi of messages raises the
  message error. Nodes that keep their elements answer their own way, an
  animation curve gives `[()]` for `keyTimeValue` whatever its keys.
- `getAttr` gives `None` for the data it cannot show, meshes, curves,
  surfaces, lattices, `Int64Array` and `matrixArray`, with a value or not
  and connected or not. `floatArray` data is shown. A component list comes
  as the strings `.ma` writes (`['f[0:2]']`), an empty list for the
  `objectGrpCompList` of an object group with no components, and `None`
  for other component lists with no value.
- A plug that takes any data (`choice.input`, the `dagSetMembers` of a
  set, the placeholders of a reference, generic attributes) shows what the
  plug driving it gives. Numbers come as decimals in centimetres, radians
  and seconds whatever the scene's units, the numbers of a compound as one
  tuple of decimals, strings and arrays as they are, a mesh or a message
  as `None`. The time of a compound stays in the scene's unit, and its
  message counts for 0. A compound with a child that is neither raises
  the mixed type error, so the `instObjGroups` of a member of a set does.
  With nothing connected the plug gives the number the file stores, or
  `None`.
- The plug of a member of a set gives `None` until Maya has read the
  `instObjGroups` of the member, and raises once it has.
  `scripts/mayapy/dump_commands.py` reads them all first.
- The placeholder of a reference that is not loaded holds 0, and a
  compound it drives shows 0 for each child (`scale` gives
  `[(0.0, 0.0, 0.0)]`).
- `getAttr -type` names a multi with no element `TdataCompound`, a multi of
  messages `message`.
- A multi with one element per instance of the node (`worldMatrix`,
  `instObjGroups`) is named with no index, the path of the node tells the
  element (`blockShape.instObjGroups.objectGroups[0]`). Node classes flag
  such multis, but for `instObjGroups`.
- `listConnections` on a multi with no index answers for its elements and
  for what is under them, on an element for the element alone.
- `ls -materials` lists the nodes connected to `defaultShaderList1.shaders`
  and `ls -textures` those connected to `defaultTextureList1.textures`,
  whatever their types. `shadingNode` makes these connections and
  `createNode` does not, so a `lambert` made with `createNode` is no
  material for `ls`, and a `multiplyDivide` connected to the shader list is
  one. `ls -readOnly` lists nothing while references are not loaded.
- `getAttr -multiIndices` gives the indices of the elements of a multi, as
  many as `getAttr -size` counts, and `None` and 1 for a plug that is no
  multi.
- `getAttr` of elements (`cubeShape.vrts[*]`, `cube.worldMatrix[*]`) of a name
  several nodes share gives those of each node, the last node first, and
  passes over the nodes that have none.
- `listAttr -scalar` keeps the attributes of one number, an address
  included, `-hasData` leaves out messages, `-unlocked` locked plugs,
  `-string` takes patterns of the attribute's own long name, or of its short
  name with `-shortNames`, which gives the short names of the multis and of
  the attribute.
  `-multi` lists the elements Maya made, which depends on what was asked
  before.
- `addAttr -query` answers in centimetres, radians and seconds. A nice name
  the file does not give is `""`, enum names and categories that are not
  set are `None`, a top attribute is its own `-parent`. `-dataType` of a
  number is `TdataNumeric`, of a time `time` and `TdataNumeric`, of a
  compound `TdataCompound`, which a `.mb` gives twice, and of two or three
  numbers the types that take them, its own first. The limits and their
  `-has` flags of what holds no number are `None`. Every flag gives `None`
  for an attribute of the node type.
- `getAttr` takes points by component or by plug (`rope.cv[2]`,
  `rope.controlPoints[2]`). A curve, a surface or a lattice with no history
  gives where its points are. One with a history and a mesh give what the
  shape adds to its points, and `vrts` of a mesh its points without that, in
  centimetres in every unit. The degrees, spans, forms and ranges of a curve
  or a surface come from the geometry the shape shows.
- `getAttr` of `x[*]` gives the value of each element the multi has, and of
  `x[2:5]` that of each index of the range, the default for those the multi
  lacks. One element gives its bare value, none raises `ValueError`. The two
  may have a child after them (`x[*].child`). `setAttr` shares the numbers it
  is given out among the elements in order, and raises `RuntimeError` "Not
  enough data was provided" when they are too few. A locked or connected
  element refuses the whole call.
- `convertUnit` answers text, and `Unknown unit type` for a value with a unit
  Maya does not know. An unknown `-fromUnit` or `-toUnit` raises.
- `sound` with a file writes the `filename`, the `offset` and an `endFrame`
  equal to the offset. Maya works out the length later. A sound of the same
  text for a file edits the node that has it. The end of an edited sound is
  its offset plus its source end less its source start.
- `setAttr`, `setKeyframe` and connections hold no time attribute to its
  minimum or maximum, and `attributeQuery` gives those of an added one as
  `addAttr` was given them, in any unit.
- `setKeyframe` with no value keys what the plug last gave when something asked
  for it. In a session where nothing read a curve since its last keys, Maya
  keys the value from before them.
- `listConnections -skipConversionNodes` gives the plug beyond a
  conversion node. `namespaceInfo -currentNamespace` is the root one, `:`,
  and `-absoluteName` puts `:` before each name. `currentTime -query` is
  `time1.outTime` in the scene's time unit.

### What edit commands do

Measured in Maya 2022 and 2025 (`scripts/mayapy/dump_edits.py`).

- `setAttr` takes numbers in the scene's units, one per child for a
  compound of numbers. It reads no more values than it needs and ignores
  the rest, raises `RuntimeError` when one is missing ("Error reading data
  element number 3"), and does not take a list for a compound of numbers.
  `-type "double3"` and the like change nothing.
- A whole number takes a decimal rounded to the nearest, a half away from
  zero (2.5 gives 3, -2.5 gives -3). A boolean takes what rounds to 0 or 1.
- A number past a limit raises `RuntimeError` ("Cannot set the attribute
  'x' past its maximum value of 5."), unless `-clamp` is given. The limits
  of an enum are its first and last fields, and a number between two
  fields is taken.
- A locked plug, a plug under a locked one, one of an element of a locked
  multi and a connected plug raise `RuntimeError` ("The attribute 'x' is
  locked or connected and cannot be modified."). A compound with a child
  that is locked or connected raises "A child attribute of 'x' is locked
  or connected and cannot be modified." and no child changes. The message
  names the node with no path and the plug by its long name, without the
  compounds above it but for elements, `ramp1.colorEntryList[0].colorG`.
  A plug an animation curve drives takes the value. Maya saves
  it with `setAttr -av` and shows it until it reads the curve again.
- A multi with no index raises ("is a multi. Its values must be set
  individually."), and an element the file does not hold yet is added.
- Text needs `-type "string"`, else "'x' is not a simple numeric attribute.
  Its values must be set with a -type flag.". A string array takes a count
  then the strings, not a list.
- A value comes before the flags of the same call, so `setAttr x 5 -lock
  on` sets then locks, and `setAttr x 5 -lock off` on a locked plug fails.
  `-keyable on -channelBox on` shows the plug in the channel box, not
  keyable. Flags on a compound do not reach its children, but for a lock.
- `getAttr -settable` is also false for a plug with a locked child and for
  an element of a locked multi, whose own `-lock` stays false.
- A locked node (`lockNode`) still takes values and `-keyable`. It refuses
  `setAttr -lock` ("is from a locked node, so it cannot be locked") and
  `rename` ("Cannot rename a locked node."). So in a `.ma` the `lockNode`
  statement comes after the `setAttr` statements of its node.
- Maya saves the lock of a multi in `.mb`, not in `.ma`, and reads it from
  both. It does not save the lock of a default node, nor a value set on an
  attribute that is not writable.
- `rename` returns the new name as Maya names nodes. A name a sibling has,
  or any node that is not in the hierarchy, gets the next free number at
  its end (`grpB` gives `grpB1`), while a name used under another parent is
  kept. A namespace the scene lacks is dropped, characters names cannot
  have become `_`, digits at the start go, and a name left empty raises
  "New name has no legal characters.". No node takes a word of MEL as its
  name (`do`, `for`, `in`, `int`, `float`, `matrix`, `on`, `source`,
  `shared` and the like), which gets the next number as a name that is
  taken, `do1`. The nodes Maya makes in every
  scene, its default nodes, the startup cameras, `lightLinker1` and the
  layer managers with their default layers, raise "Cannot rename a read
  only node." and stay when deleted. A node made with `createNode -shared`
  renames and deletes like any other, also once the file is read again.
  `createNode -shared` makes nothing for a name a node has, whatever its
  type, but a node of the DAG numbers a name only nodes outside the DAG
  have, `createNode transform -s -n lambert1` makes `lambert2`.
- `connectAttr` returns what Maya prints, the nodes by their own names
  and the attributes down from their top parent with no index ("Connected
  source1.translate.translateY to compounds.numbers."). `disconnectAttr`
  does too ("Disconnect ... from ...").
- A destination takes one connection. A second one raises `RuntimeError`
  ("'x' already has an incoming connection from 'y'."), unless `-force`
  replaces the first. A parent and its child each take their own. The
  same connection again raises "Maya command error", and nothing with
  `-force`. A locked destination raises "is locked and cannot be
  connected.".
- Numbers of any kind connect, and compounds with as many numbers. Maya
  puts a `unitConversion` node between a length, an angle and a plain
  number that do not count alike, so not between a length and a plain
  number in a scene in centimetres, and a `timeToUnitConversion` node
  after a time. A number does not connect to a compound nor a string to
  a number ("Data types of source and destination are not compatible."),
  but a compound connects to one number, a message to a number, and a
  number to a message the destination can write. A number into a whole
  number rounds a half away from zero, 0.5 gives 1. `-lock` with
  `-nextAvailable` locks nothing. A set counts as members
  the object groups connected to it, a `.message` connected there is no
  member.
- A source must be readable and a destination writable ("The attribute
  'x' cannot be connected to 'y'."). A plug under the elements of a multi
  named with no element is not found ("The destination attribute 'x'
  cannot be found."). A multi with no index is refused
  ("Incompatible multi-attribute parent levels."), unless `-nextAvailable`
  is given and its indices do not matter (`dagSetMembers`), where the
  connection takes the element after the highest one taken. Attribute classes tell that
  (`indexMatters`), `addAttr -indexMatters false` for added ones.
- `disconnectAttr` raises "There is no connection from 'x' to 'y' to
  disconnect" for plugs that are not connected, a child of a connected
  parent included, and "is locked and cannot be disconnected." for a
  locked destination. Given the ends of a connection that goes through a
  `unitConversion` node, it removes both connections and the node. The
  layer managers keep their default layers, disconnecting them answers
  "Can not disconnect." and changes nothing. `setAttr` on `defaultLayer`
  raises "Maya command error".
- Maya stores a connection from an instanced node by the path of the
  instance, with no index on `worldMatrix` or `instObjGroups`
  (`connectAttr "|copies|heroInstance|heroShape.wm" ...`).
- A disconnected plug keeps the value its source gave. Attribute classes
  say otherwise for some (`disconnectBehavior`): the element of
  `dagSetMembers` and of `choice.input` goes, others go back to their
  default.
- `connectionInfo -sourceFromDestination` gives the source of the parent
  for a child of a connected compound, and nothing for a multi named with
  no index.
- `addAttr` makes a `double` when no type is given, and gives the long
  name for the short one or the reverse when one is missing. It raises
  `RuntimeError` for a name with other characters than letters, digits and
  `_` or with a digit first ("Long name 'x' contains invalid characters."),
  for a name the node has, long or short ("Found no valid items to add the
  attribute to."), for a type Maya lacks, for a locked node and for the long
  name `attributeAliasList` or the short name `aal` ("Long name
  'attributeAliasList' is reserved."), and `ValueError` for a missing node.
- Maya gives some attributes more than was asked. A `bool` gets the limits
  0 and 1, a `byte` and a `char` 0 and 255, an enum its first and last
  fields, or 1000 and -1 with no names. A message is not storable, a multi
  with `-indexMatters false` not readable, and every writable attribute is
  cached internally (`-ci true`). The default and the limits are read in
  centimetres, radians and seconds whatever the scene's units, and the
  default of a time is dropped.
- `addAttr` of a `byte` or a `char` keeps the limits 0 and 255 whatever
  is given, once the default is within the limits given, and writes
  `-min 0 -max 255`. Maya gives a default out of 0 to 255 and reads it
  back as zero, which is refused.
- `addAttr` takes limits given the wrong way round the other way, `-min 5
  -max 2` gives 2 and 5, and keeps soft limits as given. A default out of
  the limits gives way to zero, and zero out of them to the minimum, or to
  the maximum when there is none, so `-min 1` alone gives a default of 1,
  `-min 0 -max 1 -dv 3` and `-min -1 -max 6 -dv -8` a default of 0, and
  `-min -4 -max -1` a default of -4. Measured in Maya 2022 and 2025.
- An enum with no names is written `-min 1000 -max -1`, and its default
  stays 0. Maya 2022 and 2025 read that statement back as -1 and 1000,
  while the `.mb` of the same scene keeps 1000 and -1. The commands
  answer what the file says in both formats.
- A compound is made once all its children are added. Until then neither
  the compound nor its children exist, and a file saved meanwhile has
  none. A child past the count raises "Too many children on this
  compound.".
- Given several nodes, `addAttr` leaves out the locked ones and those
  that have the name, and raises only when no node is left. A node named
  twice gets the attribute twice in Maya 2022, while Maya 2025 raises
  "Maya command error" and adds nothing. The commands do as Maya 2025.
- Maya writes the flags of an `addAttr` statement in this order: `-r`, `-w`,
  `-s`, `-dcb`, `-is`, `-ci`, `-uaf`, `-h`, `-k`, `-uac`, `-m`, `-im`, `-sn`,
  `-ln`, `-nn`, `-ct`, `-dv`, `-min`, `-max`, `-smn`, `-smx`, `-en`, `-at` or
  `-dt`, `-p`, `-nc`. The statements come after `rename -uid` and before the
  `setAttr` of the node, the `ATTR` chunks after `CREA`.
- Maya 2025 did not save an attribute added to `lambert1`, a default node
  with nothing else to save.
- `attributeQuery -minimum`, `-maximum`, `-softMin` and `-softMax` raise
  "Can only query -min for attributes with a min value." for a number
  with no such limit, and give nothing for text and data. Soft limits are
  doubles, also on an attribute of 32-bit floats.
- `deleteAttr` removes an attribute a file added, with its children, its
  values and its connections, and each plug it drove keeps or drops its
  value as for a disconnect. Named by an element, it removes the whole
  multi. It raises `RuntimeError` for a child of a compound, for an
  attribute of the node type, for a locked attribute and for a locked
  node, and `ValueError` for a missing one. An attribute that drives a
  locked plug stays, with "Connection not made ... Destination is
  locked.".
- `createNode` names a node after its type then a number, the first one
  no node has (`transform1`). A shape made with no parent gets a transform
  of its own, named after the shape when its name ends with `Shape`
  (`spotShape` under `spot`), else after the type (`locator1` above
  `locatorShape1`), in the namespace of the shape (`noNs:ks` under
  `noNs:curve1`). Some types take another name, a `mesh` is
  `polySurfaceShape1` under `polySurface1` and an `objectSet` is `set1`.
  The table `CREATED_NODES` holds the name of each type, measured in Maya
  2022 and 2025 by `scripts/mayapy/dump_node_creation.py`. A transform
  whose name is taken gets the next number and the shape follows it
  (`a1Shape`), but a shape in a namespace keeps its name
  (`ns:target1|ns:targetShape`).
- A name given to `createNode` loses the characters names cannot have, a
  `_` takes their place and digits at the start go. A node outside the DAG
  takes no name another node has. A node of the DAG takes the name of
  nodes under other parents, and the one under the same parent goes by a
  path from then on (`grpB|grpA`). A name taken gets the next number no
  node has (`grpA1`). A parent Maya does not find, or a parent given to a
  node outside the DAG, is ignored. `-shared` gives `None` for a name
  that exists. Maya connects `defaultColorMgtGlobals` to a new `file`,
  `movie`, `psdFileTex` and image plane.
- The nodes `createNode` adds come after the nodes the file creates and
  before its connections. Maya lists a node added under the world after
  the others in `ls -dagObjects`, and a child added to a parent after its
  other children.
- `delete` removes a node with what is under it and their connections.
  Maya refuses its default nodes, the four nodes every scene creates
  (`layerManager`, `defaultLayer`, `renderLayerManager`,
  `defaultRenderLayer`) and shared nodes, with no error. A locked node
  raises "Cannot delete locked node", a node with a locked node under it
  is kept with no error, and a plug name is ignored when the node has the
  attribute. The locked node error comes only when no node Maya refuses
  was given too. A locked plug the node drove keeps its value and its lock.
- `delete` also removes the nodes that lose their purpose. Per node type,
  measured on every type of Maya 2022 and 2025, a node goes once it has no
  input left (`1`), or none on either side (`2`), or stays (`-`), and the
  same once it loses an output. An animation curve goes with its last
  output and a utility node such as `multiplyDivide` too, a `network` with
  its last input or output, a `choice` and a `groupId` once nothing is
  connected to them. A set goes with its last member, a constraint with
  its last target, a bind pose with its last joint and not with its last
  skin cluster, a skin cluster with its last joint, not before when it has
  no geometry left. A transform left with
  nothing under it by a constraint
  that goes this way, or by `delete -constraints`, goes too, and so do
  those above it left with nothing. A joint, a locked node and a transform
  whose constraint is deleted by name stay. Other transforms, shapes,
  shading groups and render layers stay. Deleting a mesh removes the component sets of its faces and their
  group ids, and the element of `instObjGroups.objectGroups` each used.
- Maya links a shading group made by `createNode` to the light linker only
  once it reads the file again. Its own file of the same scene gives these
  links too, so they are not written.
- `parent` moves nodes under the last one named, or under the world with
  `-world`, and gives their new names. A shape moves with its transform
  unless `-shape` is given, a parent that is a shape stands for its
  transform. A node that is there already is skipped, and Maya 2022
  raises when it moved none where Maya 2025 gives `None`. A name a sibling
  has gets the next free number, like `rename`, shapes included
  (`cube1|cube1Shape`). A node under the node it would go under raises
  "Cannot parent an object to one of its children", a locked node "is
  locked and cannot be reparented". A locked parent takes children. The
  node moves last in the file, after the nodes the file creates, with what
  is under it.
- `fileInfo` stores its value with quotes, backslashes, tabs and line ends
  escaped, and `fileInfo -query` gives it that way. Keys are stored as
  given. `.mb` holds that text, and `.ma` writes it between quotes as it
  is. A new key goes after the others, a key set again keeps its place.
  On save Maya writes its own keys again (`application`, `product`,
  `version`, `cutIdentifier`, `osv`, `UUID`).
- `setAttr -size` is a hint that changes nothing, `setAttr -edit` changes
  nothing either.
- `addAttr -edit` takes the limits, `-defaultValue`, `-hasMinValue`,
  `-hasMaxValue`, `-category`, `-niceName` and `-enumName`, numbers in
  centimetres, radians and seconds. Other flags raise "The 'addAttr'
  command does not support editing this flag.", `-hasSoftMaxValue` among
  them, when they come alone, and are left out next to one it takes.
  `-hasMaxValue false` drops the maximum. A limit past the other one is
  ignored, two given the wrong way round are swapped. A default past the
  limits is ignored, a hard limit past the default takes the default along,
  to the minimum when both are given, and the plug keeps its value. Limits
  and defaults of what holds no number are ignored. New enum names widen the
  old limits, an empty text takes the names out and leaves the limits, and
  Maya drops a value that follows the one before, `off=0:on=5` is stored
  as `off:on=5`. A locked node takes the edit, an attribute of the node
  type raises "is not a dynamic attribute".
- `connectAttr` from a length or an angle to a number of another unit, or
  the other way, puts a `unitConversion` node between them, with the next
  free number. Its `conversionFactor` takes the source from internal units
  to the scene's and then to the internal units of the destination, 0.01
  for a length into a number in metres, 57.2957795 for an angle in
  degrees. A compound gets one node. A time into a number gets a
  `timeToUnitConversion` node, a number into a time a
  `unitToTimeConversion` one. In centimetres and radians a length or an
  angle goes into a number with no node.
- `disconnectAttr` given the two ends of a conversion deletes the node and
  the destination keeps its value. `delete` of a conversion node connects
  its source to its destination again, through a new node. `connectAttr
  -force` over a conversion leaves the old node with its input.
- `sets` makes a set of the nodes given, of the selection with none, an
  empty one with `-empty`, named `set1` without `-name`. A DAG node is a member by its
  `instObjGroups`, another node by its `message`. A shading group,
  `-renderable`, goes into `renderPartition.sets`, gets a `materialInfo`
  node and its links on `lightLinker1`, and without `-noSurfaceShader`
  the surface shader of a new scene, `lambert1` in Maya 2022 and
  `standardSurface1` in Maya 2025. Its link takes the first free element
  of `lightLinker1.link`, one a deleted shading group left included, and
  `listConnections` lists its link, its `materialInfo`, its shadow link,
  then its partition. A shading group takes the surfaces and particles
  under a transform given as a member, grandchildren included, and leaves
  out other shapes, a camera or a light, and nodes outside the DAG, with
  no error. `sets -name` leaves out a namespace the scene lacks, where
  `createNode` keeps it.
- `sets -addElement`, with `-edit` or not, adds members, the last named
  first, a member there already stays once, and components merge with
  those of the set. A set added to itself or to one of its members raises
  `RuntimeError` "Cannot add set "a" to set "b" as it would cause a cycle",
  and a node that is no set "The argument provided is NOT a set". An object
  that is a member by some of its components only is added whole. `-remove`
  takes whole objects out and leaves their components. `-forceElement` takes
  an object out of the other shading groups of its partition, `-addElement`
  raises "Cannot add the following items to the set since they would break
  the exclusivity constraint".
- Components in a set are an object group of their shape, an element of
  `instObjGroups[0].objectGroups` with their list, one for each set and
  each kind of component. A new `groupId` node gives it its number and goes
  into the set's `groupNodes`. The group takes the element after the
  highest one the shape has had. It goes with its `groupId` node when it
  loses its last component. A component number past the last stands for the
  last one.
- A shape that is whole in a shading group and has some faces forced into
  another one keeps the others in a group of their own. A shading group
  takes the faces of a mesh only, its vertices and edges are left out with
  no error. Faces that come from several groups can stay in several groups of
  one set, and `-remove` of the shape takes the first one connected.
- `listSets -object` of a shape gives the sets it is in whole, then the set
  of each of its object groups, twice for a set of faces and vertices. Of a
  component it gives the same but the sets that have none of it, and of a
  plug nothing.
- `duplicate` puts the copy of a shape with components in sets in the same
  sets by the same components, with new `groupId` nodes.
- `shadingNode -asShader`, `-asTexture` and `-asUtility` connect the new
  node to `defaultShaderList1`, `defaultTextureList1` or
  `defaultRenderUtilityList1`. `-asLight` makes a transform and a shape,
  puts the transform into `defaultLightSet` and the shape's `lightData`
  into the next free `lightList1.lights`, gives the transform and selects
  the shape. A type that is no shader is made all the same.
- `addAttr -query -dataType` of an attribute of two, three or four numbers
  gives the types it also takes in the order the `ATTR` stores them,
  `long3`, `short3`, `float3`, `double3` for a `long3`, and
  `reflectanceRGB` then the float, double, short and long triples for a
  `reflectance`. An element stands for its multi.
- `select -hierarchy` takes each node named, then what is under it parents
  first, but intermediate shapes and what is under a shape. A node named
  that is selected already goes last, also with `-add`, and what comes
  along with a name, under it or in the set it names, stays where it is.
- `move`, `rotate`, `scale` and `xform` take a set for its members, those of
  the sets in it too. `xform` edits transforms only and passes over the
  other nodes and the plugs. The three others take a shape for its
  transform, which moves twice when both are named. A set that is selected
  stands for nothing. `xform -query` raises `RuntimeError` "No valid objects
  supplied to 'xform' command." with no transform and "Only one object
  allowed for a query." with several.
- `parent` counts a name given twice once, and one node goes under the
  node selected last.
- `move`, `rotate` and `scale` take the selection when no name follows
  their numbers, an empty list included. Other commands take it for no
  argument only, `delete([])` deletes nothing. With nothing given and
  nothing selected they do nothing and raise nothing.
- `listConnections -skipConversionNodes` lists a conversion node's
  input and output connections as the plugs beyond it, and none of its
  other connections.
- A transform keeps its translate, rotate and scale within the limits
  that are on. `setAttr`, `move`, `rotate`, `scale` and `xform`, also
  with a matrix, store the nearest value allowed. A limit that is off
  changes nothing. `getAttr` of a limited plug a curve drives gives the
  value within the limits, the key keeps its own.
- A constraint whose driven node is among its targets raises
  `RuntimeError` "Object cannot be constrained to itself.". A target
  named twice counts once.
- `aliasAttr` stores the plug by its own name when it is under no
  element of a multi (`translate.translateY` as `translateY`), and with
  its path otherwise (`renderLayerInfo[0].renderLayerColor`). An alias
  names its plug in `getAttr`, `setAttr` and the connection commands.
  `aliasAttr -query` of a name no node has gives nothing.
- A plug named through a multi with no index is not found
  (`ValueError` "No object matches name" for `keyframe`, `keyTangent`,
  `listConnections` and `getAttr`, `RuntimeError` "... is not a unique
  name.  Cannot add alias." for `aliasAttr`), but through a multi with an
  element per instance, which takes the index of the instance.
- `editDisplayLayerMembers -query` names the members by their own names,
  which several may share, and by full paths with `-fullNames`. Given a
  node that is no layer it raises `RuntimeError` "'name' is not a display
  layer.", given a set "First argument must be a display layer.". Nodes
  put in the default layer are all counted, those it held included.
- `renameAttr` of an attribute the node lacks raises `RuntimeError` "No
  valid object to rename was specified.". A key on a bool or enum plug
  takes spline and step tangents whatever tangents are asked.
- `aliasAttr` takes a name an attribute could have, letters, digits and
  `_` with no digit first, and raises `RuntimeError` "Maya command
  error" for another. `addAttr -query`, `keyframe` and `keyTangent`
  find a plug by its alias too.
- A deformer name with a character other than letters, digits, `_`,
  `:`, a space or `-`, or with a digit first, raises `RuntimeError`
  "Invalid deformer name was specified.". A deformer on an intermediate
  shape raises "No deformable objects selected.", after the name check.
- `namespace -addNamespace` under a `-parent` the scene lacks raises
  `RuntimeError` "Parent namespace 'name' does not exist.". A nested
  name makes each namespace on the way.
- `setKeyframe` with fixed tangents raises `RuntimeError` "Cannot set
  in-tangents to fixed.  Use auto, clamped, fast, flat, linear, plateau,
  slow, spline, or stepnext.", the out-tangent message also lists step.
  A type Maya lacks raises "Unrecognized tangent type.  Use clamped, ..."
  before that, in `keyTangent` too, each with a list of its own.
  `setDrivenKeyframe` raises the same and makes no curve then.
- `keyframe -query` of a compound plug gives the keys of its children.
  With several curves Maya 2025 lists them in the order of the
  attributes, Maya 2022 in the order of the first connection of each
  plug, from it or to it, the children of one compound together where
  the first connection of any of them came. Maya 2022 also gives a place
  to a plug whose lock or keyable state was set, which is not followed.
- A component is named by the transform of its shape when the transform
  has no other child but intermediate shapes, `block.f[0:2]`, and by the
  shape otherwise, `blockShape.f[0:2]`, in `sets -query`, in the selection
  and in what `ls`, `filterExpand` and `polyListComponentConversion` give.
  Each path of an instanced shape goes by its own transform.
- A primitive or locator made with a name keeps the whole name before
  `Shape`, digits included, `o55` gives `o55Shape`, and with the number
  a taken name got, `defaultResolution1Shape`. Default names put the
  number last, `pCubeShape1`.
- `transformLimits` leaves a value that is connected where it is, outside
  the new limits too, and brings a locked one within them.
- A constraint command given a constraint of its own type last adds
  the targets to that constraint. Given a node under a shape it raises
  `RuntimeError` "Invalid Object.".
- `hide` and `showHidden` of a node whose visibility a curve drives set
  the value until Maya reads the curve again.
- `setKeyframe` with no `-value` keys the value the plug has now, at
  the current time, whatever the time of the key. With `-insert` it
  keys the value of the curve at that time, and nothing on a plug with no
  keys. A compound stands for its children in every key command, and the
  curves take the names of the children (`ball_translateX`).
- An orient or parent constraint turns a target into the space of the
  driven node by the rotation of one matrix, the target's parent matrix
  times the inverse parent matrix of the driven node, scale and shear
  taken out. Under a sheared or unevenly scaled parent that is not the
  rotations of the two matrices in turn. The orient `offset` and the
  parent `targetOffsetRotate` turn in the rotate order of the driven
  node. Positions average as the weighted sum times one over the total
  weight.
- Each target of an orient or parent constraint gives a quaternion, the
  one of its own angles, then of its joint orient, then of the angles
  Maya gives the matrix above it, with a parent constraint's
  `targetOffsetRotate` first. Its sign follows the angles, a whole turn
  more on an axis gives the opposite quaternion, so a target at 400
  degrees pulls another way than one at 40. `interpType` tells how the
  targets with a weight blend. Average, the default, sums the
  quaternions by weight and normalizes. Shortest and longest start from
  the first target and go to each next one by its share of the total
  weight, the short or the long way round. Targets whose quaternions
  cancel out, turned exactly opposite ways, give no rotation at all, and
  half a turn less a millionth of a degree gives the usual blend. No flip
  takes of those two
  the one nearer the rotation in `lastTargetRotate`, read in xyz order,
  and cache the way `interpCache` names. With one target no flip and
  cache are average.
- Of the angles that give that rotation, a constraint with one weighted
  target in the rotate order of the driven node outputs those nearest
  the target's own, each within a half turn of them, so a target at 400
  degrees gives 400. An orient constraint does so only when its rotation
  is connected whole, the compound or the three angles. Otherwise the
  output is the set whose angles add up to less. An orient constraint
  composes its `offset` with that, or adds it angle by angle with
  `useOldOffsetCalculation`, and keeps the rotation before the offset in
  `lastTargetRotate`. `-maintainOffset` stores the node's rotation
  composed with the targets' rotation undone, in that rotate order.
  Measured on 472 random constraints in Maya 2022 and 2025. A no flip
  blend depends on what the constraint gave last, which Maya keeps in
  the file, so Maya itself may answer otherwise once it opens the file
  again, 7 of 40 such constraints did.
- A constraint command given a node that has a constraint of its type,
  or that constraint, adds its targets to it, each with a weight
  attribute named after the target and its index, and takes the rest
  values again.
- An edit that turns a node stores, of the angles that give the
  rotation, the set that adds up to less in absolute value: `xform
  -matrix`, `xform -rotation -worldSpace`, `rotate -worldSpace`, `parent`
  keeping the place, `xform -rotateOrder` to another order. A relative
  `rotate` or `xform -rotation -relative` stores the set nearest the old
  angles plus the given ones. `xform -rotation` stores the angles given,
  and `xform -rotateOrder` to the order the node has changes nothing.
  Measured on 160 random nodes.
- `listConnections` of a name with a `|`, a `:` or a first digit in its
  attribute raises `TypeError` too. `joint` puts the new joint under
  the transform of the DAG node selected, a joint or not, and connects
  the scale of a parent joint only. A set or another node selected
  changes nothing, two DAG nodes raise `RuntimeError` "Only one
  transform or joint can be selected for creation".
- `keyframe`, `keyTangent` and `findKeyframe` of a node or a compound
  several curves drive take the curves in the order of the attributes
  in Maya 2025, added attributes last, and in the order they were
  connected in Maya 2022, also once the file is read again. Maya 2022
  keeps the children of a compound together, `translateY` keyed after
  `visibility` comes right after a `translateX` keyed before it, and
  `listConnections` lists the node's connections that way too.
  `findKeyframe` reads the keys of all of them as one list of times.
- `keyframe -query` leaves out the curve of a locked plug, by plug and
  by node, and counts none of its keys. `cutKey` leaves it too.
  `keyTangent -query`, `findKeyframe` and `getAttr -time` still read
  it, and so does `keyframe` given the curve.
- A number that drives a bool, an enum or a whole number is rounded to
  the nearest whole one first, a half away from zero. A key of -0.23
  on `visibility` reads false, one of 0.5 or -0.9 true.
- `instance` names its copy after the node, with no namespace but the
  current one, and with the next free number always, `ns:target` gives
  `target1`. `duplicate` keeps the name when it is free, `target`. A
  curve made for a plug is named after the node with no namespace,
  `target_translateX`, and for a node under a shape after its own name.
- `xform -rotateOrder` leaves a rotate order that is locked or
  connected, and the rotation with it. `aliasAttr` names a multi with
  an element per instance with its index, `worldMatrix[0]`.
- `listSets -allSets` lists every set, the last made first, whatever
  `-type` asks, with five sets of the session that `ls` hides,
  `defaultLastHiddenSet`, `defaultHideFaceDataSet` and
  `defaultCreaseDataSet` before `defaultObjectSet`, `internal_standInSE`
  and `internal_soloSE` before `initialParticleSE`. `-type 2` keeps the
  sets of deformers. With no object and no flag Maya answers by format.
  `listSets -object` lists the sets the whole node is in, then those its
  components are in by object group. `-extendToShape` adds the sets of
  the node's shape, of the node again when it has none.
- `namespace -relativeNames` is off by default. On, names lose the
  current namespace and those of the root take a leading colon,
  `:grpA` and `target` in `ns`.
- `scale -worldSpace` by one factor for the three axes scales as in
  object space, to the factor or by it with `-relative`. With factors
  that differ Maya leaves the transforms as they are and scales the points
  of every mesh, curve and surface under the node along the axes of the
  world, about the node's scale pivot or `-pivot`. Of several names the
  points go first, then the nodes from the last one named. Locators and
  joints stay. `xform -centerPivotsOnComponents` centers the pivots on the box
  of the points of the shapes, the control points of a curve.
  `polyEvaluate -accurateEvaluation -boundingBox` takes each point to
  the world, rounds it to a 32 bit float, and boxes those, of several
  meshes together. Areas are the same with it.
- `referenceEdit -removeEdits` drops edits only with `-successfulEdits`,
  which while a reference is not loaded are all of them, `-failedEdits`
  alone drops none. It takes a reference node for all its edits, a node
  for those that name it, its children left out, or a plug, by a full
  path or the end of one, and `-editCommand` keeps to one kind, where
  `setAttr` leaves the locks. A connection edit goes with what its
  placeholder held. A name that matches nothing raises nothing, a wrong
  `-onReferenceNode` raises `RuntimeError`.
- `directionalLight`, `ambientLight`, `pointLight` and `spotLight` make a
  light as `shadingNode -asLight` does, name the transform and let the
  shape follow, answer the shape and select the transform, never under
  what is selected. An edit answers an empty string.
- `scaleKey -newStartTime -newEndTime` takes the keys of the `-time` range
  to the new one and leaves the values alone, whatever `-valueScale`.
  Without a new range `-valueScale` scales values about `-valuePivot` and
  `-timeScale` scales times about `-timePivot`, a negative one mirrors
  them. Maya holds the time pivot in seconds and the factor as 32 bit
  floats, so the pivot is the tick nearest that float: frame 5 at 24
  frames a second is a tick short, and a scale of 2 about it lands every
  key a tick late (5.000000170068027). The first and the last key picked
  are scaled so, the keys between keep their share of the way, the time
  they come to rounded to the nearest tick, a half away from 0. A key
  scaled past keys left alone goes between them. It
  answers how many curves changed. A `-time` range of one time sends its
  keys to the new start. When no key moves, only the keys scaled and their neighbours get
  their tangents worked out again.
- `delete -channels` deletes the curves of a node, those the key commands
  mean by its name, and `-staticChannels` those of them whose keys all
  hold one value. `-timeAnimationCurves` off keeps the curves of time,
  `-unitlessAnimationCurves` off the driven keys. `-constraints` deletes
  the constraints connected to a node either way, those that drive it and
  those it is a target of, but for one connected to a locked plug of the node
  named. The plugs keep the values they had then. With no node and nothing
  selected they delete nothing.
- `delete -inputConnectionsAndNodes` breaks the connection into a plug.
  The node that drove it goes too when it is outside the DAG and drives
  nothing else, and only that node, what drives it stays. A conversion
  node on the way goes with the connection. A transform named alone is
  left as it is.
- `pickWalk` goes round the children of a parent, and the nodes of the
  world with Maya's cameras first, `right` by default. A node with no
  parent or no child stays. An instance walks from the path it is named
  by. Given no node with nothing selected, it selects the first node of
  the world that Maya did not make, whatever the direction, and answers
  nothing in a scene with none. `select -all` takes the nodes outside
  the DAG
  that Maya does not make itself, then those of the world.
- `listHistory -historyAttr` and `-fastIteration` list what the command
  lists without them, `-groupLevels` may leave a node out.
  The evaluation manager is off in a batch session, and `cycleCheck
  -evaluation` too.
- `objectCenter` is the center of the box `xform -worldSpace -boundingBox`
  gives, of a shape too, and with `-local` that of the `boundingBox`
  attributes. The box of a joint holds its own place. A component counts as
  its shape, a pivot as its transform. Of
  several axes it answers the first, and any other plug raises its bare
  command error.
- `displaySmoothness -polygonObject` 1 to 3 sets `displaySmoothMesh` of
  the meshes at or under the nodes to 0, 1 or 2, hidden ones too,
  intermediate ones never. 0 does as 1 and more than 3 as 3. Its query
  answers the level given in the session, 0 for a mesh given none,
  whatever the file holds.
- `colorManagementPrefs` reads and writes `defaultColorMgtGlobals`,
  `renderingSpaceName` its `workingSpaceName` and `cmConfigFileEnabled`
  its `configFileEnabled`. An empty `configFilePath` changes nothing, a
  space or a view Maya's configuration lacks raises `RuntimeError`.
- `hilite` marks nodes, which leave the selection, `ls -hilite` lists
  them in the order they were marked. Their plugs, their components and what
  is under them stay selected.
- `hide` takes a node, what is under it and their components out of the
  selection, and the plugs of the node when it was selected itself. With no
  name, `hide` and `showHidden` pass over the plugs, the components and the
  nodes outside the DAG that are selected. `hide` of components of a mesh
  hides faces, those of the vertices or edges named, in a set named after the
  shape (`boxShapeHiddenFacesSet`). A pivot given to `hide` or `showHidden`
  stands for its node, and `hide` of what is selected drops every component
  from the selection. `group` passes over plugs and
  components, and raises `RuntimeError` "Not enough objects or values." when
  nothing else is selected.
- `xform`, `move`, `rotate`, `scale` and `showHidden` write nothing on a
  referenced node when no number changes, and the three numbers of a triple
  when one does. `setAttr` always writes its edit.
- A batch session starts with `help
  -popupMode` on and `displayPref -materialLoadingMode` `immediate`, and
  leaves out a mode it does not know.
- `setAttr` on a plug a constraint drives raises nothing and gives the
  value until the constraint computes again. `delete` of a node that
  animation layers drive deletes the blend nodes and their curves
  along, the layers stay.
- `getAttr`, `keyframe` and `addAttr -query` of a name with a `|` or a
  `:` after its first dot, or a digit right after it, raise `TypeError`
  "Object name is invalid". `aliasAttr`
  of a plug of a node the scene lacks raises its "is not a unique name"
  error. `setKeyframe -inTangentType step` keeps the default tangent,
  no tangent steps into a key.
- Limits bound what drives a plug as well. A key of 77 on a translate
  limited to 2 reads 2 with `getAttr`, and the node's matrix follows,
  the key keeps 77. A curve made for a plug that has an alias is named
  after the alias, `node_alias`.
- `instance` of a transform with no child makes a transform and gives
  the node a parent more with no matrix, a state this library does not
  write.
- `setAttr -type` reads an array of numbers (`doubleArray`, `floatArray`,
  `Int32Array`) from its first value, a list, or one number that makes an
  array of one, and leaves the values after it out. `Int32Array` drops
  what comes after the point of a number. `vectorArray` and `pointArray`
  take a count, then as many lists, more are left out. A vector of fewer
  than 3 numbers is filled with 0, and a point gets 1 for a fourth number
  it lacks. A matrix is one list of 16 numbers, or 16 numbers given one
  by one, more are left out. A value Maya cannot read raises `Error
  reading data element number N` with the value, an empty text for one
  that is missing. With no value nothing is set. An empty array is
  stored with a count of 0, and `getAttr` shows it as nothing. A
  `fltMatrix` attribute stores a matrix of numbers rounded to 32 bit
  floats. A matrix attribute set with no `-type` raises `Maya command
  error`, matrix data the message of data attributes.
- A default node the file does not name gets a record once an edit has
  something to keep, `select -ne :lambert1;` after the last default node
  of a `.ma`, a `SLCT` group after the last one of a `.mb`.
- `connectAttr -lock` locks the destination through the connection, and the
  file keeps that lock with the connection, `connectAttr -l on` in a `.ma`.
  `getAttr -lock` answers it, `setAttr -lock off` takes it off, and the plug
  stays locked with nothing into it when its source is deleted. A copy of the
  node has the plug locked and no connection.
- A locked plug keeps its connection. `disconnectAttr`, `connectAttr -force`,
  `delete -channels` and `delete -inputConnectionsAndNodes` raise or skip it
  with a warning, and `delete` leaves a node whose deletion would break a
  connection into a locked plug it would go with ("Skipping deletion of 'x'
  due to locked attributes.").
- `connectAttr` tells why it makes no connection in this order, the source not
  readable ("Source attribute must be readable."), a multi with no element
  asked ("Incompatible multi-attribute parent levels."), then the types ("Data
  types of source and destination are not compatible."). When the destination
  is not writable it says that alone. `disconnectAttr` of two missing plugs
  tells the destination first, and "The destination attribute cannot be found."
  for a node named with no attribute.
- `addAttr`, `deleteAttr` and `renameAttr` refuse a locked node, and
  `deleteAttr` and `renameAttr` a locked attribute. `addAttr` on several nodes
  adds to those it can. Maya 2022 prints the reason as a warning and raises
  the last line of the text only, Maya 2025 raises it whole. `deleteAttr`
  deletes none of its attributes when it refuses one.
- `addAttr` of a limit the other one crosses drops the new limit with a
  warning. At creation a minimum above the maximum swaps the two, and a default
  out of the limits is dropped.
- `removeMultiInstance` of a connected element needs `-break`. An element that
  is locked stays when it is named alone or in a range, with the error "Cannot
  remove locked attribute 'a.mu[2]'.", and goes with the others when the whole
  multi is named.
- `group`, `reorder` and `parent` refuse to take a child from a locked parent
  or to change the order of siblings when one is locked ("Node '|grp' has
  locked children and cannot be reordered."). `parent` skips a node that is
  under the target already, with a warning.
- `createNode -shared` answers nothing and makes nothing when a node of the
  name exists, but a DAG node does not count one outside the DAG. `-parent` of
  a type outside the DAG warns and is ignored, and a parent that is not there
  puts the node in the world with a warning.
- `delete` of faces with nodes named in the same call deletes the DAG nodes and
  the sets too, and leaves the other nodes and the locked ones with no error.
  A locked node named alone raises "Cannot delete locked node 'x'.". One named
  with nodes that are deleted, and a node above a locked one, stay in silence.
- `upAxis` is not saved, a file tells nothing of it. In a batch session
  `selectMode` answers false for objects and for components and takes no
  mode, and `selectPref` holds its switches for the session.

### Where transforms are

Measured in Maya 2022 and 2025 on the fixture `transforms`.

- A transform's `matrix` is the scale pivot taken away, the scale, the
  shear, the scale pivot and its translation, the rotate pivot taken away,
  the rotate axis, the rotation in its rotate order, the rotate pivot and
  its translation, then the translation, for points as rows. A joint's is
  its scale, rotate axis, rotation, joint orient, the inverse of its
  `inverseScale` when it compensates its parent's scale, then its
  translation. `xformMatrix` is the same.
- A joint has pivots too, which its attributes hide. The scale pivot is
  taken away before the scale and given back after the shear with its
  translation, then the rotate pivot is taken away before the rotate axis
  and given back after the joint orient with its translation. `xform
  -query -rotatePivot` in the world answers the joint's origin all the same.
  `matchTransform` leaves out the rotate pivot and counts its translation,
  point and parent constraints subtract both. `-pivot` of `rotate` and
  `scale` does nothing to a joint.
- A scale within 1e-12 of 0 counts as 1e-12 in matrices, and the value
  stored stays.
- `parentMatrix` is the offset parent matrix times the world matrix of
  the parent, and the offset parent matrix alone for a node that does not
  inherit its parent's transform. `worldMatrix` is `matrix` times
  `parentMatrix`. Matrices are in centimetres whatever the scene's unit.
- `xform -query` gives the node's own translation, rotation, scale,
  shear, pivots and matrix in its parent. With `-worldSpace` the
  translation is that point in the world, the rotate pivot is the pivot
  with its translation and the node's translation, the scale pivot the
  pivot through the world matrix. The scale is what the world matrix
  splits into, scale then shear then rotation. The rotation is the node's
  own, its joint orient for a joint, then the rotation of what is above
  it, with no rotate axis. Maya composes the two as it composes an aim
  constraint's offset and its aim: what is above the node gives the set
  of angles that add up to less, then the composition is the set nearer
  the sum of both, each angle within a half turn of that sum. So a node
  turned by 300 degrees under a turned parent answers angles of several
  hundred degrees. Measured on 120 random nodes. The shear stays the
  node's own. Lengths and angles are in the scene's units, the matrix in
  centimetres.
- `xform -query -objectSpace -translation` gives what the node's matrix
  moves by, its pivots included, along the node's own axes, its scale,
  shear and rotation undone. Without a space it gives the translation.
  `xform -objectSpace -translation` sets the translation back that way.
  `xform -query` of a node that is no transform raises "No valid objects
  supplied to 'xform' command.".
- The `worldMatrix` and `parentMatrix` of a shape are the world matrix of
  its transform.
- `xform`, `move`, `rotate` and `scale` leave a locked or connected
  number as it is and set the others, with no error. A node named twice
  moves once.
- `xform -relative` adds the translation, in the world with
  `-worldSpace`, turns the rotation as a relative `rotate`, and multiplies
  the scale and the shear, which know no world. With `-worldSpace` the node
  turns by the angles in its own rotate order between what is above it and
  its inverse. `-relative -matrix` puts the matrix after the node's own,
  with `-worldSpace` before the inverse of the parent's world matrix.
  `-absolute` is the default, and queries answer
  the same with either. `xform -query -pivots` gives the scale pivot then
  the rotate pivot. Setting a pivot keeps the node in place: the rotate
  pivot translation makes up for the rotate pivot, the scale pivot
  translation for the scale pivot. `-zeroTransformPivots` sets the pivots
  and their translations to zero and puts in the translation where the
  matrix puts the node.
- `xform` sets its flags in this order: the rotate order, the scale pivot,
  the matrix, the scale, the shear, the rotate pivot, the rotation, the
  translation, then `-zeroTransformPivots`, each on the node as the ones
  before left it. With `-matrix` the other values are left, but the pivots,
  set before it, and `-zeroTransformPivots`. `-shear` leaves a joint as it
  is, with no error.
- A pivot given or asked with `-objectSpace` is on the node before its scale
  and shear `S`. The scale pivot is so already. The rotate pivot is the
  pivot given, less the scale pivot, through `S`, plus the scale pivot and
  its translation. `-relative` adds the pivot given through `S`, and with
  `-worldSpace` the one given turned back from the world. With
  `-worldSpaceDistance` a distance is divided by how much longer it is once
  in the world, but a scale pivot with no `-objectSpace`.
- `xform -relative -objectSpace` moves along the node's own axes, scale and
  shear included, and turns about them. `-relative` alone moves in the
  parent and adds a turn after the node's own.
- Absolute `rotate` and `scale` set the node's own values whatever its
  parents, so does `-objectSpace`. `rotate -worldSpace` sets what makes
  the node turned so in the world. `rotate -relative -objectSpace` turns
  about the node's own axes, `-forceOrderXYZ` takes the angles in xyz
  order, absolute ones too, which become the same rotation in the node's
  order. A relative rotate keeps the angles nearest the sum of the node's
  angles and the angles given, those first written in the node's rotate
  order when given in another. `rotate -relative -worldSpace` turns about
  the axes of the world: Maya writes the turn between the parent's world
  matrix and its inverse, scale and shear left in, after the joint orient
  of a joint, reads angles straight from that matrix, which a shear makes
  no rotation, and turns the node by them in its parent. One axis flag (`-rotateY`) sets that axis to the first number.
  `-pivot` keeps the given world point where it is through the rotate pivot
  translation, or the scale pivot translation for `scale`, the translation
  is left. `-preserveChildPosition` keeps the transforms under the node
  where they are in the world.
- `move -objectSpace` moves along the node's own axes, its scale included,
  `-worldSpaceDistance` takes the distances in the world. `move
  -rotatePivotRelative` puts the rotate pivot at the point.
- `group -empty` makes a transform named `null1` unless given a name, under
  `-parent` or the world, and selects it. `spaceLocator` makes a transform
  `locator1` and its shape `locatorShape1` (`locShape` for a locator named
  `loc`), puts `-position` in the shape's `localPosition`, selects the
  transform and gives its name in a list. The `worldPosition` of a locator is
  its `localPosition` through the matrix above it, one element per instance.
- `hide` sets the visibility of the nodes off, `-allObjects` that of every node
  under the world, the default cameras too. `showHidden` sets it on, `-above`
  for the parents too, `-allObjects` for every DAG node. A locked or connected
  visibility stays, but one a curve drives. `hide` takes the nodes, and those
  under them, out of the selection, but not their plugs. With `-allObjects`
  nothing stays selected.
- `createDisplayLayer` makes a layer named `displayLayer`, then
  `displayLayer1`. It takes the first free `layerManager.displayLayerId`
  element, connects it to the layer's `identification`, stores there the
  layer's id (its element, or `-number`), and gives the layer the next
  `displayOrder`. Unless `-empty` it puts in the nodes given or selected and
  what is under them, shapes included, or the nodes alone with
  `-noRecurse`, through `drawInfo` into their `drawOverride`. The order of a
  layer's members changes between sessions. `editDisplayLayerMembers` moves
  nodes into a layer and gives how many moved. The default layer holds the
  nodes no other layer holds, but the default cameras.
- A matrix that mirrors splits into a negative scale along z, and the
  rotation is read with the third axis turned round. Constraints and
  `matchTransform` read it with the three axes turned round, their scale is
  still negative along z.
- `matchTransform` takes the selection for no argument only. It gives the nodes what a point, an orient and a scale
  constraint to the target would. The rotation is the target's own, then
  the target's parent matrix, then the node's inverse parent matrix, the
  joint orient taken out for a joint, whose parent matrix also counts the
  inverse of `inverseScale` whether or not it compensates scale. The scale
  is the target's own times the scales of those two matrices. The target is
  read once, before any node moves. Locked and connected numbers stay. A
  shape stands for its transform and other nodes are passed over. With
  fewer than two it raises `RuntimeError` "At least one source and one
  target object is needed to match transforms. Found 1." `-pivots` moves
  the pivots to those of the target in the world and leaves the node, and
  does nothing to a joint.
- `xform -rotateOrder` keeps the orientation, with `-preserve` or not.
- `move -worldSpaceDistance` and `xform -worldSpaceDistance` go along the
  axes of the space asked by a distance measured in the world: the numbers
  given are divided by how much longer they are there, the scale of the
  node counted with `-objectSpace`.
- `xform -query` refuses the flags that only edit ("'xform' command flag
  '-preserve' cannot be used for queries."). It warns of a scale or a shear
  asked with neither `-relative` nor `-worldSpace` ("Cannot query absolute
  scale.  Defaulting to relative.") and of a shear asked with `-worldSpace`.
- `makeIdentity -apply` refuses a node whose limits leave out 0, or 1 for a
  scale, as it does for a node under it.

### Animation curves

Measured in Maya 2022 and 2025 on the fixture `curves`, one curve per
tangent type, infinity type and weighting, and on the curves of `units`,
`queries` and `deps`. The evaluation itself follows AnimX
(github.com/Autodesk/animx, Apache 2.0), which gives Maya's values to the
last bit when it gets Maya's tangents.

- `ktv` holds each key's time in the scene's time unit, or the input of a
  curve of no time (`animCurveU*`), and its value. `kit` and `kot` hold
  tangent types where they differ from the curve's `tan`: 1 fixed, 2
  linear, 3 flat, 5 step, 6 slow, 7 fast, 9 spline, 10 clamped, 16 plateau,
  17 step next, 18 auto, and in Maya 2025, not 2022, 27 auto mix and 28 auto
  ease.
- `kix`, `kiy`, `kox` and `koy` hold a tangent's x in seconds and y in
  internal units, centimetres or radians. An unweighted tangent is one
  long, a weighted one three times the step to its control point. Maya
  takes the tangents a file stores, of every type, and computes those it
  does not store. A file of keys edited by the commands stores every
  tangent, the computed ones too, with the size of each array
  (`setAttr -s`, a `FLGS` size chunk), which Maya needs to read them. `ktl` holds the tangent locks, on by default, `kwl` the weight
  locks, off by default, `kbd` the breakdowns. Maya writes `wgt` for
  unweighted curves only, a curve with no `wgt` is weighted.
- Spline tangents point from the previous key to the next one, at an end
  to the one neighbour. Clamped tangents are spline tangents that go flat
  next to a key within 0.05 internal units in value. Plateau tangents go
  flat at the ends, and where a control point a third of a span away leaves
  the values of the two keys of its segment, theirs or that of the tangent
  facing them on either side. A plateau tangent that faces them never does,
  and only the slope counts on a weighted curve. Linear tangents point to the
  neighbour on their side, and are zero at the ends when Maya reads a file.
  Slow ones rise by 0.5772 internal units a second, fast ones by 1.732.
  Step and step next tangents are zero, flat ones point along time. Auto
  tangents are AnimX's. Weighted tangents are as long as the span on their
  side.
- A span is linear when the out tangent of its first key and the in
  tangent of its last key are both linear.
- `keyTangent -inAngle` is the angle of a tangent drawn with frames along
  and the scene's units up, in the scene's unit of angle, also on a driven
  key curve, whose tangents take the frames of a second as those of a curve
  of time do. The fields of view of `camera` and the rotation given to
  `lattice` are in that unit too, the angle of `polyEditUV` in degrees.
  `-inWeight` is one for an unweighted tangent and zero for none, for a
  weighted one a third of its length in frames and the scene's units.
- Maya takes the input of a curve of no time as a 32 bit float, and gives
  the value of a curve of time in whole ticks, rounded down.
- Maya opens a file at its `time1.unwarpedTime`, `currentTime` sets it with
  `outTime`.
- `findKeyframe -which next` past the last key gives the last one, and
  `-which previous` before the first the first. Curves of no time answer 0.
- `setInfinity` edits plugs, not curves, and `setInfinity -query` of a
  curve answers nothing.
- `setKeyframe` gives a plug no curve drives a curve named
  `<node>_<long attribute name>` with `tan` 18 and `wgt` off, of the kind of
  the plug (`animCurveTL`, `TA`, `TT`, `TU` for the others). New keys get
  auto tangents, keys of `bool` and `enum` plugs spline in and step out. A
  key at a time a key has changes its value and keeps its tangent types. It
  answers how many plugs got a key, none for a locked plug.
  `setDrivenKeyframe` makes an `animCurveU*` curve the driver drives, through
  a unit conversion for an angle, its inputs in the driver's scene units.
- A curve named several times, or by its name and by the node it drives,
  counts once, at its first place. Vertices, edges and faces among the
  objects of a key command name no curve.
- `keyframe` given nothing to change moves the keys to the time 0, and
  answers how many. With several keys on a curve that raises "Cannot move
  keys", as two keys at one time would. With `-relative` nothing moves.
- `keyframe -query` gives what several flags ask key by key, the index, the
  time, then the value, and with `-breakdown` of the breakdowns only.
  `-keyframeCount` and `-name` take no `-timeChange` or `-valueChange`,
  "Invalid flag combination". `-keyframeCount` with `-eval` is 0.
- `findKeyframe` looks for the next key when `-which` is left out. With no
  curve it answers the time it was given, or the current time.
- `delete -channels` of a plug deletes the curves of that plug.
  `delete -constructionHistory` passes over plugs and components.
- `cutKey -clear` answers 0, `cutKey` how many curves lost keys, which
  Maya then keeps in its clipboard. A curve left with no key goes, and the
  plug it drove goes back to the value it holds, its default when it holds
  none. A range of keys may be text with a colon, open on a side that
  names no number, `":4"` or `"6:"`.
- No key is selected once a file opens. With none selected `keyframe
  -query -selected` answers nothing, 0 with `-keyframeCount`, and
  `-animation keys` changes nothing. `keyframe` and `cutKey` given no node
  with nothing selected raise `TypeError` "Error retrieving default
  arguments", `keyTangent` answers 0. `keyframe -option over` lets a key pass
  others.
- `selectKey` picks keys of curves as the other key commands do and answers
  how many curves had some. `-remove` and `-clear` answer how many curves had
  keys selected before. A curve taken out of the selection and put back goes
  last. The key commands given nothing take the keys selected, and given
  `-time`, `-index` or `-float` with keys selected and no node they raise
  "Cannot use -time, -index, or -float flags with keyframes selected".
- A range of keys is a tuple of one or two numbers, a list raises
  `TypeError`. `-index` several times picks several keys, and refuses ranges
  that way. `-time` several times picks several times and refuses ranges too.
- `copyKey` and `cutKey` keep keys for `pasteKey`. The tangent into the last
  key and out of the first of a part of a curve become fixed, unless they
  step. With `-option curve` a key goes in at each end of the range first.
- `pasteKey` puts the first key copied where it was, or the start of the
  range copied at the time asked. `insert`, the default, moves the keys from
  there on later by the width pasted, `merge` keeps them, `replace` takes out
  those of the range, `replaceCompletely` all of them. Each of the `-copies`
  starts where the one before ends, `-connect` lifts the first value to that
  of the curve. A plug takes the keys of the plug of its name in Maya 2025,
  those copied in the same place in Maya 2022. Every tangent of the curve is
  worked out again.
- Pasted on nodes, the keys of the first node copied go to the first node
  named and so on, those of a single node to all of them. Pasted on plugs,
  named or picked by `-attribute`, the curves copied go to the plugs in the
  order named, whatever their nodes. The curves of a single node start over
  after the last, those of several nodes run out. A node with no key in the
  range copied takes one turn and gives nothing, and Maya 2022 leaves out a
  node with no curve at all. In Maya 2025 a plug takes the curve of its name
  first, when only one node gave one, and that takes no turn.
- `setKeyframe` on a curve named itself with no value puts a key on the curve
  as `-insert` does.
- A breakdown is a mark on a key, which `setKeyframe -breakdown` and
  `keyframe -breakdown` set. When the keys around it move in time and it does
  not, it keeps its share of the way between the nearest keys that are no
  breakdown, and past the last one it moves as much. A new value without
  `-breakdown` clears the mark.
- `keyframe -edit -relative` raises "Cannot move keys" when a key would go
  back past one that is not picked.
- `filterCurve` goes through the times of the keys of the three rotates of a
  node in order. Of the two sets of angles that give the same rotation, each
  moved by whole turns to within half a turn of the angles before, it takes
  the one whose three angles change least in all. A rotate with no curve
  named, or past its last key, counts as 0. The keys of the curves named are
  left selected, and no others, from the key nearest `startTime` to the one
  nearest `endTime`, the later of two as near.
- `filterCurve -filter simplify` keeps the first and the last key of the range.
  Of the others it goes through, it leaves one out when the line from the last
  key kept to the next key passes within `tolerance` of it, a share of the
  range of the values. A key nearer than `minTimeStep` to the last one kept goes
  too, and one whose next key is further than `maxTimeStep` stays. Keys closer
  than `timeTolerance` to the next one are left out until they span it. Times
  are in seconds. The keys kept are made again with the tangent types of new
  keys and are left selected. A locked curve is counted and left.
- `filterCurve` passes over driven key curves with a warning in Maya 2025, and
  counts them in Maya 2022. `snapKey` moves keys to multiples of
  `timeMultiple` and `valueMultiple`.
- `keyTangent` leaves the curves of boolean and enum plugs with
  `-stepAttributes` off. `keyTangent -global` holds the tangent types
  new keys take, auto for both and not weighted in a batch session.
  `setKeyframe`, `setDrivenKeyframe` and `bakeResults` follow it,
  `setKeyframe -insert` does not. A query of both types answers the in
  type then the out type.
- A node named alone to `keyframe`, `cutKey`, `keyTangent`, `scaleKey`,
  `findKeyframe` or `delete -channels` means the curves of its keyable
  plugs. A plug that is not keyable, or shown in the channel box only, is
  left out. Under a transform come the keyable plugs of every shape right
  below it, intermediate ones too, never those of child transforms. A
  pattern names every node it matches (`ctrl*`, `ctrl?.translateX`), a
  shape with its transform. Maya goes through the nodes in the order `ls`
  gives them, and from the last one when the pattern names a plug, which
  tells the order of the curves made and of the answers.
  `-attribute` names a plug on the node and on each of those shapes,
  keyable or not, and a name none of them has is left out with no error.
  A compound stands for its children. `setKeyframe -attribute` counts a
  plug only a shape has twice in what it returns.
- `setKeyframe`, `setDrivenKeyframe` and `bakeResults` take a node named
  alone with no `-attribute` as its keyable plugs and those of its
  shapes, locked ones left out. `setKeyframe` passes over a plug a driven
  key drives and gives `-value` to every plug. `bakeResults` bakes the plugs
  something drives but the locked ones, named alone or not.
- Keys on a translate or a rotate that something else than a curve drives
  go through a `pairBlend`, the keys into its first side and what drove the
  translates, or the rotates, into the second, both groups together for a
  parent constraint. The node gets an attribute named after the constraint,
  `blendPoint1`, `blendOrient1` or `blendParent1`, which drives the weight
  of the blend. It starts at 0, the side of the keys. A constraint made on
  keyed channels makes the same blend and starts it at 1, its own side. The
  attribute then goes by the name the constraint has before `-name` counts,
  so `-name` changes nothing of it.
  `setKeyframe` passes over a scale or any other plug something else
  drives, and over plugs that take no connection or are not writable.
- `setKeyframe` and `bakeResults` take a node named twice once, but a plug
  or a curve named twice counts twice, and a pattern takes the curves it
  finds as if they were named.
- Driven keys of a second driver go through a `blendWeighted`, which adds
  up its inputs, one curve for each driver. Driven keys on a plug keyed
  over time do too, and keys over time on that plug then change nothing.
  Key commands find the keys of a plug through several blends.
- `setAttr`, `move`, `rotate`, `scale` and `xform` set a plug an animation
  curve or a constraint drives. Maya shows the value until something the
  plug is computed from changes, the time for a curve, and saves none of
  it. `setKeyframe` with no value keys the value shown.
- `setKeyframe` steps the keys of boolean and enum plugs.
  `setDrivenKeyframe` and `bakeResults` give them the tangents of any
  other plug.
- Maya passes over a driven key curve that has one key at a driver value
  above 0 when a key command names no `-float` or `-index` range.
  `keyframe -query` answers nothing for it and the edits change nothing,
  by its node, its plug or its own name. One key at 0 or below, or two
  keys, are found. `delete -channels` deletes the curve all the same.
- A namespace stays for the session once its nodes are renamed out of it
  or deleted, until `namespace -removeNamespace` takes it away. No file
  keeps a namespace no node is in.
- `namespace -addNamespace` and `-rename` of a name with characters Maya
  changes take the next number when the name they make is taken, `ns c`
  becomes `ns_c1` next to `ns_c`, where `ns_c` fails.
- `namespace -absoluteName` gives the namespace made, set, renamed, moved
  or collapsed with its leading colon. `-validateName` keeps the namespace
  of the name when the scene has it and drops it otherwise. `-parent`
  fails for every action when the scene lacks the namespace, an empty name
  too. `-query -isRootNamespace` tells for `:` only.
- `listAttr` names an attribute that has an alias by the alias, in every
  list and with `-shortNames` too. `-string` still matches the name of
  the attribute. `aliasAttr -query` lists the aliases by the name of the
  plug each stands for.
- `connectionInfo` names a plug by its alias, `listConnections` too but
  for the plugs of DAG nodes, `ls` never.
- Maya lists the connections of a node plug by plug, those from a plug
  before the one into it. The plugs locked, or whose keyable or channel box
  state is not that of their attribute, come first, then the others in the
  order they were first connected, the plugs of one attribute together where
  the first of them came. A `translateY` connected after `visibility`
  comes right after a `translateX` connected before it. A connection the
  flags leave out counts too, a `translateY` that drives another node
  puts the curves into `translateX` and `translateZ` before the one into
  `visibility` with `-destination` off. The elements of a multi come by
  index. In Maya a plug disconnected and connected again keeps its place,
  so does one whose state was set back, and a state set once the plug is
  connected does not move it until the file is opened again. None of the
  three is followed.
- The connections of a plug come in the order they were made, but for the
  second one, listed before the first. A plug connected to `a`, `b`, `c` then
  `d` lists `b`, `a`, `c`, `d`. What drives the plug counts as one of them,
  so a driven plug lists `a`, `b`, `c`, `d`. One cut and made again, or
  forced again, counts as made last. Those of a file count in file order,
  light links among them. `listConnections -skipConversionNodes` and the
  nodes put in a display layer together come in an order that follows no
  rule found.
- The message of a blend node into `blendNodes` makes it a member of its
  animation layer for `listSets -object`. A plug in the `dagSetMembers`
  of a layer does not make its node one. `listSets -allSets` lists the
  sets type by type, object sets, animation layers, then shading groups,
  the last made of each first.
- A plug can have a connection into it and one into a compound above it.
  `connectAttr`, `setKeyframe` and `setDrivenKeyframe` make the second as
  they make any, and `getAttr` gives what the connection made last
  gives. At another time, `getAttr -time` gave what the compound gets
  in the one case measured.
- A range of the other kind picks no key of a curve, `-time` on a driven
  key curve or `-float` on a curve over time, in queries and in edits.
  Given both, each curve reads its own.
- `duplicate` and `instance` select the copies of the nodes named that
  were selected, and leave the selection when none was. A node named
  with a node above it is copied once, with that node. A shape that was
  selected is selected again by its path under the transform `instance`
  makes. `deltaMush` selects the deformer it makes, `blendShape` leaves
  the selection.
- `bakeResults` passes over a plug driven through its compound, a
  `scaleX` whose `scale` is connected, as over a plug nothing drives.
  `setKeyframe` keys it. `delete -channels` of a curve named itself
  deletes nothing.
- The light commands make the namespace of the name they are given when
  the scene lacks it.
- `listSets -object` raises `TypeError` for a name no node has ("No
  object matches name"), a name several nodes have ("More than one
  object matches name") and a name Maya cannot read ("Invalid object
  name"). A node under a shape, a curve on a surface or its transform,
  is in the sets of that shape.
- A plug name with a character names cannot have, a space or a dash,
  raises `TypeError` "Object box.bad name is invalid", where a missing
  attribute raises `ValueError`.
- After an edit Maya works out again the tangents of the keys changed
  and of their neighbours, every tangent of the curve after `cutKey` in
  Maya 2025. A linear tangent with no key on its side then lies flat, 1
  and 0, weighted or not, where a file read gives 0 and 0. A clamped or
  plateau tangent there continues the other tangent of its key when that one
  is of another type. When only the key after it changes, the one into the
  first key takes what the other side was before that, but next to a spline
  tangent, a clamped one next to a plateau one, and a plateau one next to a
  flat one, which it follows.
- The tangents of a key just set on a new curve are 0 and 0 on both sides.
  On a lone key plateau, slow and fast ones stay so, and clamped ones stay as
  they were with the last key removed.
- `findKeyframe -time` looks from that time, `-curve` names the curves.
- `keyTangent -inTangentType step` gives the in tangent the default type, no
  tangent steps into a key.
- `keyTangent` given an angle makes the tangent fixed, and the other one of
  a locked key too, turned by as much, both held just under upright, at
  89.9999956742889 degrees, where the other one stays. An angle that points
  back in time is cut to 90 or -90 degrees, 135 to 90 and 270 to -90, and
  its weight to the height it had. The weight of a tangent
  is its length over three, in frames and units. A side named alone changes
  that side. Weights change nothing on a curve that has none but make the
  tangents fixed. `-weightLock` changes the weighted curves alone, and raises
  `RuntimeError` when none of them is weighted, after the other flags did
  their work. `-weightedTangents` on gives each tangent an x of the time to
  the next key on its side, of a second on a lone key, and keeps its slope.
- `keyTangent -edit` returns how many curves it changed. Angles, weights and
  `-lock` count a curve they leave as it was, and a curve with no key in the
  range does not count.
- `scaleKey` takes no notice of `-timeScale` for a driven key curve, nor of
  `-floatScale` for one over time, and counts the curve all the same. The
  fixed tangents of the keys picked get an x times the time scale and a y
  times `-valueScale`, made one long when the curve has no weights.
- `keyframe -edit` and `keyTangent
  -edit` answer how many curves changed, `setInfinity` an empty string.
- `playbackOptions` lives in the `before` script of
  `sceneConfigurationScriptNode`, `playbackOptions -min 1 -max 120 -ast 1
  -aet 200 `, which Maya runs as it opens the file. Maya answers 1 for
  `-by` and 0 for `-playbackSpeed`, which the script does not set. An edit
  answers the value the first flag given has then, in the order `-min`,
  `-max`, `-ast`, `-aet`, and sets them in that order. An end that passes
  the other end of its range moves it to a frame away. An end of the
  playback range moves the animation range to hold it, an end of the
  animation range moves the playback range inside. `-min` above `-max`
  swaps the two, and the same value for both leaves a frame between them.
- `-by`, `-loop`, `-view`, `-playbackSpeed` and `-maxPlaybackSpeed` of
  `playbackOptions` last for the session, no file holds them. `-by` 0 or less
  becomes the least step with a warning, a speed below 0 and a word Maya lacks
  raise.
- `-shape off` keeps a key command from the shapes under the transforms named.
  Without it a transform stands for its shapes too, and a plug of a shape can
  be named by its transform.
- `bakeResults` with no `-time` samples from the first to the last key of each
  curve, and takes no plug something else drives ("Can only bake animation
  curves when no time range is specified"). A curve can be named itself.
  `-oversamplingRate 2` takes twice as many samples. Locked plugs are passed
  over, and with `-simulation` the plugs nothing drives get keys too.
- `setKeyframe` with several `-value` needs as many as there are times. One
  value goes to every time.
- `setDrivenKeyframe -query` answers `-driver` or `-currentDriver` with the
  plugs that drive, None for a plug no driven key curve drives. `-driver` only
  works in a query, and not with `-driven`.
- In a session Maya keeps some values a file read gives otherwise: a linear
  in tangent of a first key stays as it was, a plug keyed at another time
  keeps its value until the time changes. The commands answer as Maya does
  once it reads the file. The key that becomes the first after `cutKey` keeps
  the tangents it had in Maya 2022, Maya 2025 works them out again.
- Maya counts the time of a key in whole ticks. `scaleKey` between new
  times lands a key on the nearest tick (32.105263095238094 at 24 frames
  a second for 30 + 40 / 19), in both formats.
- `scaleKey -newStartTime -newEndTime` with no `-time` fits all the keys
  of each curve. An open end of the range (`"5:"`, `":14"`) is the first
  or the last key of each curve, the end given stays the same for all.
- `cutKey -option curve` keeps the curve around the range. It brings the
  range within the keys of each curve, the start no later than the last
  key, puts a key at each end as `setKeyframe -insert` does, the start
  first, and removes the keys between the two. The first and the last
  key of a curve stay, so a range past both ends leaves those two. A
  range of one time changes nothing, and counts the curve when a key is
  there. A range before the first key counts nothing, a range after the
  last key counts the curve. With `-clear` it returns 0. `-time` with
  `-index` raises `Cannot specify both an index and a time`, and an
  option Maya lacks `Not a recognized option`.

### Namespaces, copies and history

Measured in Maya 2022 and 2025 on `names`, `points` and `rig`.

- `namespace -setNamespace` makes the nodes `createNode`, `spaceLocator`,
  `group` and `sets` make go in it, and the names `rename` gives. Files
  hold neither the current namespace nor a namespace no node is in.
  A name given with a namespace is in the current one too, unless it
  starts with a colon. `createNode`, `group`, the primitives,
  `spaceLocator`, `shadingNode` and `camera` make a namespace the scene lacks,
  the other commands leave it out, `rename` unless the name starts with a
  colon. With a current namespace, `sets`, `joint`, `createDisplayLayer`,
  `animLayer`, `curve`, `instance`, `expression` and the deformers try a name
  that is taken again without its first colon, then without its namespace.
  `-addNamespace` raises for one that exists, `-removeNamespace` for one
  that holds nodes, unless it merges them with the root or the parent or
  deletes them. `-moveNamespace` leaves the source empty, and `-rename`
  answers the old name.
- `duplicate` copies a node with its values and what is under it, under the
  same parent, last. The copy takes the node's name with the next number, in
  the current namespace, the shapes right under it follow its name, the others
  keep theirs in the current namespace, and `-renameChildren` numbers those a
  node of the scene has. It joins the sets the original is in, once, and
  answers the copies but their shapes. A locked node gives an unlocked copy, a
  shape copies its transform. Connections into the original stay with it, and
  the copy keeps the values they gave. A copy of a node that is in a set by its
  message joins by its message. A copy goes in the display layer and the render
  layers of its original, a shape as a transform. A node named twice, or with
  its shapes, is copied once, and the answer names its copy once for each time
  it was named, before the copies of the nodes not named. Maya's default nodes
  are left out, and named alone raise `RuntimeError` "Cannot duplicate internal
  node - 'lambert1'.". The copy of a joint whose `inverseScale` is driven
  whole, by whatever node, has its own driven by the `scale` of the nearest
  joint above it.
- `reorder` moves a node among its siblings, to the front, the back, or by
  places that go round past the ends. The world's children come in that
  order in `ls -assemblies` and `ls -dagObjects`, `ls` keeps its order.
- A transform whose shape is hidden, by its own visibility or what drives
  it, or is an intermediate object, stands for itself in `listHistory`. A
  hidden transform still stands for its shape, and `listSets
  -extendToShape` takes a hidden shape too.
- `listHistory` starts from a transform's shape, from the transform itself
  with `-leaf off`. The first node takes every connection, the next ones
  only those through attributes that affect the one they were reached
  through, as `cmds.affects` tells, a plug passing on its own value. A
  node reached again through another attribute is followed again from
  there, and listed once. `-pruneDagObjects` leaves out transforms and
  shapes, constraints but the first node, and what is past them,
  `-interestLevel` the nodes whose `isHistoricallyInteresting` is lower.
  `-future` follows the plugs of a node in the order `listConnections`
  gives them. `-allConnections` follows every connection of a node,
  whatever affects what. The shape a deformer gives in
  `outputGeometry[2]` has its history through `input[2]` alone. The members
  a set takes by components go by their index, and
  `defaultColorMgtGlobals` is never listed, not even in its own history.
- `duplicate -upstreamNodes` copies what feeds the nodes too, but the default
  nodes, each once, and connects the copies as their originals. A copy of a
  shading group gets a `materialInfo` and its light links and holds nothing, a
  copy of a shader, a texture or a utility joins the Hypershade's list its
  original is in. A plug named stands for its node. Nodes outside the DAG are
  left out, with a warning, when one in it is named too.
- `duplicate` stops at the first name that finds nothing, and copies the
  nodes named before it.
- `parent` given fewer than two nodes of the DAG takes those selected after
  them, or fewer than one with `-world` or `-removeObject`. When none of the
  names given is in the DAG it fails, but with `-world`.
- `namespace` turns the characters a name cannot hold into `_`, with a
  warning, and drops the digits at the start of each part. `-add` of a nested
  name makes each namespace on the way. `-rename` takes no `:`, `-parent` tells
  where the renamed one goes. `-moveNamespace` raises on a name both have
  unless `-force` is on, and leaves the source empty.
- `listHistory -levels` upstream counts the nodes but transforms, and stops
  at the level. With `-future` a transform but the first counts for nothing
  with what it drives, with `-allConnections` every node counts. These two
  look at the node past the last level, then drop what still waits from that
  node.
- A connection into a compound does not go on through one out of its
  children in `listHistory`, the other way it does. With `a.rotate` into
  `b.rotate` and `b.rotateZ` into `c.rotateZ` the history of `c` is `b`.
- `listHistory -groupLevels` leaves out the nodes whose
  `isHistoricallyInteresting` is under 1, whatever `-interestLevel` says, and
  with `-future` lists what `-allFuture` does. `-future` without these two
  follows from a shape only what takes its local geometry (`outMesh`,
  `local`, `latticeOutput`), when something does.
- The history of a plug is that of its node, whatever drives the plug. The
  plug of a transform starts at the transform, that of its shape and a
  component at the shape. Several nodes give their histories one after the
  other, a node they share comes in each.
- Skin weights live in `weightList[i].weights`, which a file writes as one
  record of sparse lists over a range of vertices. `skinPercent` answers
  the weights in the order of the influences, nothing for a skin cluster
  that is not in the history of the mesh, and raises "No match for skin
  cluster." for another node, `skinCluster -influence`
  the nodes connected to `matrix`. A constraint's weights are added
  attributes `w0`, `w1` named after the targets, `-maintainOffset` answers
  the constraint's name. `camera` fields of view take a millimetre for
  0.03937 inches and leave out the lens squeeze.

### Animation layers

Measured in Maya 2022 and 2025 on `layers`.

- A layer goes in the `parentLayer` and `childrenLayers` of the layer above,
  the root `BaseAnimation` made with the first. It connects to it by five
  pairs of attributes, `sl` and `chsl`, `sslo` and `csol`, `play` and `cdly`,
  `pwth` and `fgwt`, `pmte` and `omte`.
- A plug put in a layer gets a blend node of its kind, `inputA` what the plug
  gave and `inputB` its value in the layer, 0 in an additive one, 1 for a
  scale but with `scaleAccumulationMode` 0, the plug's value in a layer that
  overrides and for a boolean or an enum. The plug goes into the layer's
  `dagSetMembers`, an element of a multi too.
- A new blend node is named `<node>_<attribute>_<layer>` from the whole names,
  a `_` for each `:`, and the namespace of the layer hides what comes before
  it. Renaming the layer names its blend nodes again from the names alone, in
  the current namespace.
- The three rotations of a node have a blend node each, joined into one
  `animBlendNodeAdditiveRotation` named `<node>_rotate_<layer>` once all are
  in the layer, and apart again when one leaves.
- Deleting a layer deletes those under it, their blend nodes and the curves
  into these. Each plug keeps what its blend gave.

### Curves made and frozen

Measured in Maya 2022 and 2025 on `points`.

- `joint` makes a joint under the transform of the node selected, or the
  world, at a `-position` in the world, or in its parent with `-relative`,
  where its parent is with none, named `joint1` or `name`, its parent's
  `scale` driving its `inverseScale`, and selects it.
  `-orientation` sets its `jointOrient`.
- `curve` names its transform `curve1` or `name`, its shape the next
  `curveShape`, whatever the transform is named, and selects it. Knots go
  from 0, `degree` times at each end. A shape's `.cc` holds the curve, a
  `.mb` its `NRBC` chunk.
- `makeIdentity` with no flag puts the placing values and the pivots at
  rest. `-translate off`, `-rotate off` or `-scale off` keep theirs, and the
  rotate axis and the shear go to 0 even with the three off. Plugs,
  components, shapes and nodes outside the DAG are passed over without a word.
  With `-apply` the points of the shapes take the node's matrix,
  the values go to rest and the pivots stay where they are in the parent.
  Maya freezes the transforms under the node too, and their meshes.
- `makeIdentity -apply` with `-translate`, `-rotate` or `-scale` freezes
  those only, all three with none of them, and `-jointOrient` alone
  counts as none on a transform. The shear always goes. The values not
  asked stay as they are, on the node and on every transform under it,
  and the points keep their place in the world. The pivots hold what the
  values no longer do. With `P` where the rotate pivot was and `Q` where
  the scale pivot was, both in the parent as it is once frozen, `T`, `R`
  and `S` the translation, rotation and scale that stay: the rotate pivot
  is `(P - T)` through the inverse of `R` and its translation what is
  left of `P - T`, the scale pivot is `(Q - P)` through the inverse of
  `R`, plus the rotate pivot, divided by `S`, and its translation what is
  left of that sum. A frozen translation alone on a node with no pivots
  puts the rotate pivot at the translation turned back by the rotation.
  A transform under a frozen node keeps the translation it had when only
  the rotation or the scale is frozen, so its place in the world may
  change while its points do not. A locked value to freeze raises
  `Freeze Transform was not applied because <plug> is locked.`, and a
  driven one `... because <plug> has incoming connection.`, while a value
  that is not asked may be driven. A compound one connection drives whole
  raises nothing and stays, while the points go through it. A joint of a
  skin cluster, named or under a node named, raises `Freeze Transform or
  Reset Transform was not applied because node <joint> is a joint and has
  skin attached.`, with no `-apply` too.
- A frozen locator takes the matrix on its `localPosition`, its
  `localScale` stays. An instance is left as it is with no error, and a
  shape with history gets a `transformGeometry` node between it and what
  makes it. The tweaks of a mesh with history go into a `polyTweak` before
  it. A group and a node under it can be named together, in that
  order.
- `makeIdentity -apply -normal` tells which normals a frozen mesh keeps.
  Those it had locked are kept with any number and go through the inverse
  transpose of the matrix, with no change of length. With 1 the normals
  Maya computes are locked too, with 2 only when the matrix scales the axes
  unevenly, with 0 none. 3 does as 2. A computed normal is locked at half
  the sum the faces around give it, each face its normal times twice its
  area times its angle at the vertex, in 32 bit floats. `polyNormalPerVertex
  -query -xyz` gives it with a length of 1. A mesh with history takes the
  number in `freezeNormals` of its `transformGeometry`, which does the same.
- A frozen mesh keeps its vertices and takes the move of each one as a
  tweak, `.pt[i]`, in 32 bit floats: the tweak the vertex had plus the
  move from where it was. Maya holds the vertex plus the tweak in 32 bit
  floats too. A tweak is written in the scene's unit, and Maya's own
  reading of a file in another unit than centimetres gives the points
  back within that rounding.
- `makeIdentity -apply` on a joint leaves its translation, and
  `-translate` alone changes nothing. The rotation goes to the joint
  orient, the rotation times the joint orient as xyz angles, on the joint
  and on every joint under it, and the rotate axis stays. The scale goes
  to 1 and the joints right under get their translation times it.
- `getAttr` of an attribute a transform lacks takes the one of its shape,
  `curve1.spans`. A curve shape's spans, degree and form are those of the
  curve it stores.

### Polygons modelled

Measured in Maya 2022 and 2025 with `constructionHistory` off, on the fixture
`modelling`.

- **What stays.** An edit of a mesh keeps the vertices, edges, UVs and colours
  that are still used, in their old order, and renumbers them. Creases,
  invisible faces and locked normals follow. Tweaks (`pnts`) are baked in the
  points. A colour set with no colour left keeps its name only.
- **Faces deleted** (`polyDelFacet`, `delete` of faces). When every face goes
  the last one stays, and it is selected. The other components of the mesh
  leave the selection with `polyDelFacet`, `delete` only takes out the faces
  it is given.
- **Object groups.** The group of a set the mesh has components in gets a new
  `groupId`, numbered after the highest left once the old ones are deleted. A
  set with nothing left in it loses its group. A mesh in a set as a whole gets
  none. `polyNormalPerVertex` changes no group. UVs in a set keep their
  numbers, and leave it with `polySmooth`. The new nodes take the namespace of
  the mesh, but with `delete` of faces the current one. The group of the faces
  in no shading group goes with any of these edits, `polyMoveVertex` too.
- When the faces of all the UVs a set has are deleted, their group stays with
  its `groupId` and its connections and holds nothing. The next edit of the
  mesh drops it.
- **Component tags.** Maya 2025 renumbers them, and a tag with nothing left
  keeps its name. Maya 2022 keeps the numbers and drops those past the end.
- **Vertices merged** (`polyMergeVertex`). Vertices no further apart than
  `distance`, 0.01 when not given, its sign left out, in centimetres in the
  space of the mesh, join their lowest number at their mean, and so do those
  one of them joins.
  Two vertices exactly `distance` apart stay when nothing in the mesh is
  further apart than that along an axis. Faces and edges that collapse go. A
  mean is summed in 32 bit floats, in the order of the numbers. Points are
  then multiplied by one over their count, UVs divided by it. Vertices join
  two by two, each with the lower ones near it in the order of the numbers,
  and an edge that comes with a vertex goes where the lower one has an edge to
  the same neighbour already.
- **UVs of merged vertices.** The faces are taken in order. Where corners of
  a face come together, the UVs of the others join that of the first at their
  mean, and a face that stays keeps the first one alone. A UV that a face
  before went through joins only when the first one is new, and, in a face
  that goes, when their vertices came together already.
- **Faces of no area.** A face whose area is under 5e-11 square centimetres
  counts as looking up the z axis, in the normals, the angles between faces
  and the push of an extrusion. A vertex between extruded faces that cancel
  out is pushed up z too.
- **Quads cut in two** (`polyTriangulate`). A quad is cut along its shorter
  diagonal, along the one from its second vertex as long as its square is not
  more than 1/0.999 times that of the other. When the two halves then face
  opposite ways, or one has less than the square root of 0.02 times the area
  of the other, Maya cuts off a corner instead.
- **UVs merged** (`polyMergeUV`). The UVs of one vertex nearer than `distance`,
  its sign left out, go to their mean, a UV several faces use counting for
  each. A UV that other vertices use too stays there as it was. The corners
  are taken face by face,
  and a UV that others join at several vertices ends at the mean of the vertex
  met last. With no `distance` all the UVs of a vertex merge. A set named with
  `uvSetName` becomes the current one, and the selection keeps the old numbers.
- **UVs and colours no face uses** go when faces are deleted, a mesh is
  separated or vertices are merged, even when no vertex is near another.
  `polyMergeUV` drops the UVs only. The other commands keep both, so the UVs
  keep their numbers.
- **Edges** (`polySoftEdge`). An edge is smooth when its faces turn by less
  than `angle`, 30 degrees when not given, else in the unit of the scene as
  `smoothingAngle` is. From 180 degrees on every edge between two faces is. An edge of one face or of more than two is hard, and so is one its two
  faces walk the same way.
- **Border edges.** Deleting faces leaves the edges it opens as they were.
  `polySoftEdge`, `polyExtrudeFacet`, `polyExtrudeEdge`, `polyMoveVertex`,
  `polyColorPerVertex`, `polyNormalPerVertex` and `polyNormal` of some of the
  faces then make every edge of a single face hard, whatever they are given.
- **Normals Maya computes.** Those of the faces around are weighted by the
  angle of each corner, worked out from its cosine as a 32 bit float. A face
  with holes looks as its outline does. An extrusion takes the angle of its
  `smoothingAngle` to the nearest whole turn, so 270 counts as 90.
- **Faces turned over** (`polyNormal`). A face keeps its first vertex and is
  walked the other way.
- **Meshes joined** (`polyUnite`). The points are those of the world in 32 bit
  floats, one mesh after the other. Locked normals go through the inverse
  transpose of the matrix and are not made unit length again. The faces of a
  mirrored mesh are walked the other way from the same first vertex. UV sets
  join by name with `mergeUVSets` 1, and with 0 a taken name gets a number
  after it, so `map1` gives `map11`. Colour sets join by name. The shapes given
  go, and the transforms this leaves empty, but
  the sets they were in stay. The result has the `displaySmoothMesh` and the
  current colour set of the first mesh.
- **Component tags of meshes joined.** Those of one name join. In Maya 2025
  faces and edges of one name give a tag of nothing, in Maya 2022 the edges of
  the faces are added to the edges. The mesh of a `.mb` gives only the tags
  its `MESH` holds, which may be fewer than the `gtag` records of the shape.
- **Pieces** (`polySeparate`). Each piece becomes a mesh under the old
  transform, in the order of their first faces, with its UVs and colours
  numbered as its faces use them, and without the colour sets that have no
  colour. Maya 2022 gives them no tags.
- **Names.** With no `name` transforms are `polySurface1` and shapes
  `polySurfaceShape1`, each numbered on its own. With one, transforms take the
  free name and their shape is that name with `Shape`. Later pieces take the
  numbers after the highest one in use, with as many digits as the name, so
  `part007` is followed by `part008`. When the name has a namespace or
  characters Maya replaced, every shape takes the name as asked instead.
- **Numbers skipped.** `polySeparate`, and `polyUnite` in Maya 2025, leave
  `groupId` numbers unused, two per set the meshes are in as a whole and one
  per group made. `polyUnite` in Maya 2025 puts the faces in no group in the
  first set with a group of faces, through `ciog.cog`.
- **Face from points** (`polyCreateFacet`). The UVs are the points seen along
  the normal, fitted in the unit square with `texture` 1, a corner each with
  2. With 1 the first side runs along u, and v grows to its left, seen with
  the normal towards the eye. When the shortest turn that brings the normal to
  z leaves that side along -x, to 1e-5, v grows to its right instead, which
  mirrors the UVs. An empty tuple between points starts a hole.
- `polyNormalPerVertex -query -allLocked` gives one value for everything
  named, the other queries one per face vertex. They come face by face around
  each vertex, from its border or from its last edge.
- `polyInfo` writes `FACE` or `EDGE`, the number and the vertices in columns of
  seven characters, and `Hard` for a hard edge.
- `polyInfo -nonManifoldEdges` lists the edges of more than two faces and those
  their two faces walk the same way. `-nonManifoldVertices` lists the ends of
  those edges and the vertices whose faces make more than one fan,
  `-laminaFaces` the faces that have the edges of a face of a lower number.
  They answer mesh by mesh, by the name of the transform, for the whole mesh
  when components are named, and `None` when there is nothing to tell.
- `polyColorPerVertex -remove` takes the colour of the corners named. The
  colours left are numbered again in the order the faces use them, and a set
  with none left keeps its name only.
- `polyEvaluate -vertexComponent` and `-edgeComponent` count the vertices and
  edges with a crease with those selected.
- **Faces extruded** (`polyExtrudeFacet`). The faces keep their numbers and the
  new ones come after, side by side along the borders of the faces given. The
  push is along the normals in the world, those of the faces at a border
  vertex and the angle weighted mean at one inside. Edges of the new faces and
  every border edge of the mesh are smooth by `smoothingAngle`. New faces are
  in the sets and tags of the face they grow from, new edges and vertices in
  none.
- Faces that walk an edge the same way are extruded apart along it, as those
  that share none. `polyExtrudeEdge` takes such an edge as one of a single
  face, pushed along the sum of its two normals.
- When every face of a mesh is extruded together, a copy of each looking the
  other way comes first. A face with border edges only gets such a copy too.
- **Edges extruded** (`polyExtrudeEdge`). The new faces take the material, the
  sets and the tags of the face that walks the edge forward. `offset` moves
  away from that face and is in centimetres whatever the unit of the scene,
  where `localTranslateZ` is in that unit. An edge of no length is pushed as
  one along z. The UVs of a new face are a unit
  square in Maya 2022, and lie against those of the edge in Maya 2025.
- An extrusion can leave one UV on several vertices. Maya splits it when it
  opens the file, so the numbers of UVs then differ from those of the session
  that saved it. Files keep the UV shared.
- **Meshes smoothed** (`polySmooth`). The points are those of Catmull and
  Clark, but the vertices of a border stay in place. A face gives one face per
  corner, from its second vertex on. The vertices come first, then the middles
  of the edges, then those of the faces, where UVs have the faces before the
  edges. Every edge but the border ones is smooth and no normal stays locked.
  UVs are smoothed with `smoothUVs` only, and colours are halved in each face.
  Two faces share the UV in the middle of an edge when they have the same UV
  at each end of it.
- **What is selected after.** `polyExtrudeFacet` leaves the faces given,
  `polyExtrudeEdge` the last new edges, each by its own name, and `polySmooth`
  every new face after one division, nothing after several.

- **Faces laid out flat** (`polyPlanarProjection`, `polyProjection`). The UVs
  are the points seen along an axis of the world, in the square their box
  fills. `-projectionCenter` or `-projectionScale` give a rectangle instead,
  which is always seen along z, whatever `-mapDirection` is. Its center is the
  origin and its sides 1 unless they are given. With faces of the mesh selected
  before, the square is that of those faces. Vertices and edges named mean the
  faces they touch, which end up selected. Each vertex of the faces gets one
  new UV.
- `polyForceUV -unitize` spreads a face on the whole UV space, and uses again
  the UVs no other face has.
- `polyMoveVertex -scale` scales along the axes of the world, about the place
  of the mesh.
- `polyHole` lists the faces shown as holes in `.hfd` and only looks at the
  first mesh named, by one of its components too. `polyCompare` adds up 1 for
  the vertices, 2 for the edges and so on, points and normals within 1e-5 and
  UVs within 0.001. Maya 2022 only looks at how many UVs there are.
- **Cylinders and cones**. The rings go up from the bottom, each point turned
  by one more step added up in 32 bit floats. The caps come last. A cylinder
  has the component tags `bottom`, `bottomRing`, `cylBottomCap`,
  `cylBottomRing`, `cylSides`, `cylTopCap`, `cylTopRing`, `sides`, `top` and
  `topRing`, a cone `bottom` and `sides`.

### Walks over components

Measured in Maya 2022 and 2025 on the fixture `modelling`.

- **Loops** (`polySelect -edgeLoop`). A loop goes on through a vertex of four
  edges between faces, to the edge across. A closed one names its first edge
  again at its end.
- **Rings** (`-edgeRing`) go to the edge across each face of four sides.
  **Borders** (`-edgeBorder`) go breadth first from the edge, which comes last
  too. An edge between faces gives none.
- **Paths** (`-edgeLoopPath` and the like) are the part of a row between two
  edges, the shorter way round a closed one. `-shortestEdgePath` keeps close to
  the straight line between two vertices rather than short, and lists its
  edges from the last one.
- `-extendToShell` lists the faces joined by a vertex, the nearest first.
- `polySelect` answers numbers, or names with `asSelectString`, and `None`
  when it finds nothing.
- **From a selection** (`polySelectSp`). A loop or a ring with several of its
  edges selected is filled between them only, but for the longest gap of a
  closed one. Maya 2025 follows vertices along borders and both ways round a
  closed loop, Maya 2022 does not.
- **Constraints** (`polySelectConstraint`). They hold for the session and pick
  components when they are run with `mode` 3. `disable` puts back `mode`,
  `where` and what is asked of the current type, not the bounds. The bounds of
  `orderbound` and `lengthbound` may come in either order. Lengths are in
  centimetres in the world. `size` is 1 for triangles, 2 for quads and 3 for
  more sides.

### Curves and surfaces modelled

Measured in Maya 2022 and 2025 with `constructionHistory` off, on the fixture
`points`. Lengths are in centimetres in every scene.

- **A new shape.** The transform is named after the command, `loftedSurface1`,
  `duplicatedCurve1`, `fitBsplineCurve1`, or after the shape it comes from,
  `curve1attachedCurve1`, `curve1rebuiltCurve1`, `plane1rebuiltSurface1`. It
  is in the world and selected. The last three take the world matrix of the
  shape, the points of the others are in the world. A command that changes a
  shape in place clears the selection. A surface goes in
  `initialShadingGroup` and stores `vir`, `vif`, `covm`, `cdvm`, `dvu`, `dvv`,
  `cpr` 4 and `cps` 1.
- **`attachCurve`.** Each end of the curves so far is compared in the world
  with both ends of the curves left, the closest curve goes next. A curve is
  turned when one gap is smaller than all the others, by more than 1e-10. With three curves or more the
  whole is turned back so that the first runs forward. The end of the curve on
  the left is the common point, the first point of the other is dropped, its
  weights scaled to meet. The knot there is repeated as many times as the
  degree and the knots go on from the range of the curve on the left. Two
  curves whose points are all within 1e-3 raise "cannot attach a curve to
  itself". A result whose ends are within 1e-6 is closed, form 2 for degree 1
  and form 1 above. A curve named twice counts once. A curve of form 2 cannot
  be attached, one of form 1 can.
- **`rebuildCurve` through its points** (`fitRebuild`, the default). The curve
  is sampled in each span, `n` times with `n` five times its length, between
  `2 * degree` and ten times that, 6 and 60 below degree 3. That length is an
  estimate to 0.1, which can change `n` by one, and so can its last digit
  when a side is a whole number of fifths long. Parameters are the
  distances along the samples over their sum. An open curve is a least squares
  fit from 0 to 1 that keeps the ends and the directions there. A closed one
  keeps its first point and the direction there, and fails with fewer spans
  than its degree. The result is never rational. Two spans of degree 1 become
  4, one span of degree 2 becomes 2.
- **`rebuildCurve` by its control points** (`fitRebuild` off). Both curves are
  written with the knots of both and the higher degree, the points of the new
  one are the least squares solution between those, the two ends kept. A closed
  curve is opened.
- One span of degree 1 is the line between the ends, its knots 0 and its
  length. `keepControlPoints` keeps the points and not the weights, with knots
  one apart. `keepRange` 0 gives knots from 0 to 1, 1 the range the curve had
  and 2 one per span. `spans` 0 keeps the number of spans, a knot repeated
  inside counted once. `keepEndPoints`, `keepTangents`, `endKnots` and
  `tolerance` change nothing. Given several curves Maya names them all and
  rebuilds the first.
- **`rebuildSurface`** (`fitRebuild` off, the default) does the same for the
  columns then for the rows, with only the four corners kept, or nothing with
  `keepCorners` off.
- **`arclen`** adds up the spans, each estimated to 1e-6 over their number, so
  it is that far from the true length.
- **`fitBspline`** goes through the control points of the curve in the world
  with the cubic curve that does not bend at its ends, parameters the distances
  between the points, scaled to the range of the curve. With three spans or
  more it tries with 2 spans, 4 from 10 spans on, 8 from 100, 16 from 1000,
  and cuts each span in two where a point of the full curve is further than
  `tolerance`, in the unit of the scene, or than 0.1 centimetre when it is not
  given. The full curve is the answer once as many
  spans are needed.
- **`loft`.** The curves are written with the same knots, on the range of the
  first. `autoReverse` turns a curve when 11 samples of it are closer to those
  of the curve before taken backwards. Degrees 1 and 2 go straight between the
  curves, the knots the mean distance between their points. With degree 3 each column of points is a cubic curve through
  them, whose second point is a third of the first distance away in the
  direction the cubic curve through the first four points starts with, or the
  circle through three. The knots are the mean distances along the columns, 0
  to 1 for two curves, one apart with `uniform`. `sectionSpans` cuts the spans
  evenly. `reverseSurfaceNormals` puts u in place of v.
- **`duplicateCurve`** clamps the parameter of `u[]` and `v[]` to the range,
  `un[]` and `vn[]` take a share of it. A curve is copied with its own points
  and an identity matrix.
- **`pointOnSurface`** gives zeros for a parameter out of the range. `normal`
  is a unit vector as `normalizedNormal` is, and unit vectors are converted to
  the unit of the scene as lengths are.

### Rigs edited

Measured in Maya 2022 and 2025 on `rig`.

- A skin cluster stores, per vertex, the weights that are not zero, one
  sparse list per vertex over runs of vertices (`setAttr ".wl[0:99].w"`,
  a `DBLE` chunk of counts, indices and numbers with flag byte 0), after
  the size of `wl`.
- `skinPercent -transformValue` sets the influences named, then, with
  weights normalized as they change, spreads what is left over the other
  unlocked influences in proportion to their weights. Locked influences
  keep theirs, a locked one that is named takes its weight as the others do,
  and influences given more than the locked ones leave, or above 1, share
  what they leave in proportion.
- When the others all have no weight, `skinPercent` gives what is left to
  those nearest to the bound point, `maxInfluences` of them at most, each by
  the inverse of its distance to its bones where they were bound. Of
  influences as near it takes the last ones. With `bindMethod` 1 only those
  the hierarchy reaches from the nearest one count.
- `skinPercent -query -value` takes one point, and raises `RuntimeError`
  "Query point weights only for a single point." for more.
- Maya 2022 keeps the weights as given when every free influence is
  named, whatever their sum, Maya 2025 normalizes them, and shares them
  again by distance when all are 0. With a locked influence among those
  named, 2025 leaves sums other than 1, or no number.
  `-zeroRemainingInfluences` sets the others to 0, locked or not, and
  normalizes, whatever `normalizeWeights` is, and raises `RuntimeError`
  when no weight given is above 0. With `-normalize` off it keeps the weights
  given, those below 0 at 0, but for Maya 2025 with `normalizeWeights` 1,
  which normalizes them.
  `-relative` adds to the weights, `-pruneWeights` sets weights below the
  limit to 0 and normalizes, `-normalize` divides by the sum.
  `skinCluster -forceNormalizeWeights` multiplies by its inverse instead,
  a last digit apart.
- `skinCluster -addInfluence` connects the joint's `worldMatrix`,
  `lockInfluenceWeights` and `objectColorRGB` into the next element of
  `matrix`, `lockWeights` and `influenceColor`, stores the inverse of its
  world matrix in `bindPreMatrix` and 4 in `dropoff`, gives the joint its
  world matrix in `bindPose`, and adds it to the bind pose: its `message`
  to `members`, its `bindPose` to `worldMatrix`, the pose's `world` or its
  parent's member to `parents`, and its parts as an `xform` matrix.
  Influences get the attribute `lockInfluenceWeights` as an added
  attribute (`addAttr -ci true -sn "liw" ...`). `-removeInfluence` cuts the
  joint from `matrix`, `lockWeights`, `influenceColor` and the bind pose,
  removes those elements and the pose's `worldMatrix`, and keeps
  `bindPreMatrix` and `dropoff`. It spreads the weights of the joint over the
  others by normalizing when `normalizeWeights` is 1, and drops them
  otherwise. A joint named twice, or a node that is no influence, raises and
  removes none.
- `getAttr` of an `xform` matrix gives the matrix of its parts, the joint
  orient after the rotation.
- `setAttr` of a multi element to its default makes the element.
- `transformLimits` sets limits and their switches, which brings the
  values within the limits that are on. `setAttr` of a limit or of its
  switch does too, once Maya computes the value. It then keeps what it
  got when the limit goes off.
- `transformLimits -query` gives translations in centimetres whatever the
  unit of the scene, `getAttr` on the limits in that unit. It gives nothing
  for a plug or a node outside the DAG.
- `removeMultiInstance` removes an element and what is under it, with
  `-b true` its connections, and refuses a connected element without.
- Constraints: a point and a parent constraint place a target at its
  rotate pivot, `translate + rotatePivot + rotatePivotTranslate` through
  its parent matrix, an orient and a parent constraint turn it by its own
  rotation then its parent matrix's, scale and shear taken out. Targets
  are averaged by weight, positions as numbers and rotations by the
  normalized weighted sum of their quaternions. The driven node gets its
  values through `constraintParentInverseMatrix`, its translation less its
  rotate pivot and rotate pivot translate. A point constraint adds its
  `offset` to the translation, an orient constraint turns by its `offset`
  first. A parent constraint keeps per target `targetOffsetRotate`, the
  driven rotation relative to the target's, and `targetOffsetTranslate`,
  where the driven pivot is in the target's scaled and turned frame. Of
  the two sets of angles of an offset, Maya keeps the one nearer zero. A
  scale constraint takes the weighted geometric mean of the targets' scale
  times the row lengths of their parent matrix, divides by the row lengths
  of the driven node's parent matrix and multiplies by its `offset`.
- A constraint Maya makes is named `<driven>_<kind>1` under the driven
  node, with an added weight attribute per target (`<target>W0`, short
  `w0`), its own channels not keyable, `enableRestPosition` on and its
  rest values the ones it gives at once, or those the node has when made
  with a weight of 0. With no target left or none with a weight the node goes
  to the rest values, also when `-remove` takes the last target and the
  constraint with it. A scale constraint keeps its rest scale for the session,
  and rests at 1 once the file is opened again.
- `-remove` needs no `-edit` and passes over `-name` and over the objects
  that are no targets. Given one node only it answers the constraint of the
  node and removes nothing.
- `camera` names its transform after `name`, with a number Maya always
  adds, and its shape `<name>Shape<number>`. `-lockTransform` locks the
  transform's translation and rotation and the shape's center of interest
  and orthographic width.
- `ls -intermediateObjects` keeps the nodes outside the DAG and the
  intermediate shapes.
- Animation layers: a layer's `parentLayer` goes to its parent's
  `childrenLayers`, the plugs it holds to its `dagSetMembers`, its blend
  nodes' `message` to its `blendNodes`. An additive blend node gives
  `inputA * weightA + inputB * weightB`, its first input the curve or the
  blend node under it, its second the layer's curve, its weights the
  layer's `backgroundWeight`, 1, and `foregroundWeight`, the layer's
  weight times its parent's, 0 when it or its parent is muted or a sibling
  is soloed. Files hold blend nodes' outputs as values though Maya computes
  them. `animLayer -affectedLayers` lists the layers holding a plug, the
  deepest first, then the base layer, nothing for a plug that is not keyable,
  and `-findCurveForPlug` the curve
  under the lowest blend node for the base layer, the second input's for
  another.
- `bakeResults` leaves out a plug nothing drives. It keys each other plug
  at every sample of the range with the value
  Maya gives it then, or for a plug an animation curve over time drives
  directly with what the curve gives, neither rounded for a whole number nor
  held in the limits of the plug. The keys have auto tangents, on a curve
  named as `setKeyframe` names it, which takes the place of the connection
  that drove the plug. It returns how many plugs it baked. `keyframe -timeChange -valueChange`
  and `keyTangent -inTangentType -outTangentType` answer both for each key
  in turn.
- `joint -degreeOfFreedom` sets `jointTypeX`, `Y` and `Z`, and Maya
  computes `jointType` from them. `-setPreferredAngles` copies the rotation
  to `preferredAngle`.
- `renameAttr` gives an attribute the file adds the new name as long and
  short name, in its `addAttr`, its values and the connections that name
  it.
- `loadPlugin` gives the name of a plugin it loads, `None` with a
  warning for one already loaded, and `unloadPlugin` the name of one it
  unloads. `redo` raises `RuntimeError` when nothing was undone.
- `joint` gives a joint rotation limits of a whole turn either way
  (`mnrl`, `mxrl`).
- A deformer Maya makes on a mesh with no history comes before a new
  intermediate shape `<shape>Orig`, which takes every record of the mesh.
  The mesh keeps the names of its sets, its display settings and `ndt`,
  and loses its points, edges, faces, UVs, tweaks and component data. The
  original's `worldMesh` goes to the deformer's `input[0].inputGeometry`,
  the deformer's `outputGeometry[0]` to the mesh's `inMesh`, and the
  original's `outMesh` to `originalGeometry[0]`.
- `blendShape` adds `attributeAliasList`, sets each target's weight to 0
  and its `parentDirectory` to 0, lists the targets in
  `targetDirectory[0].childIndices`, connects each target's `worldMesh` to
  `inputTarget[0].inputTargetGroup[<index>].inputTargetItem[6000]` and
  names its weight after its transform, a number added for a name taken.
  Aliases are a record of their own, `ATAL` in `.mb`, `-type
  "attributeAlias"` in `.ma` (`{"alias","attribute"}` in Maya 2022), and
  plug names take them. `aliasAttr` replaces the alias of a plug, refuses
  a name taken by an alias or an attribute, and answers "" for a plug with
  none. Of several pairs it leaves out those with a plug it does not find or
  a name no alias can have, and raises when none is left. A name that is
  taken stops it, the pairs before it done. `-remove` goes through all the
  plugs, then raises for those that had no alias.
- `skinCluster` of joints and a mesh weights each vertex by the inverse of
  its distance to each joint's bone, from the joint to its child joint or
  the joint itself with none, to the power of the dropoff (4), keeps the
  `maximumInfluences` strongest (5) and normalizes. A joint with no child
  joint has its bones go to the joints right under the nodes it holds, no
  deeper. Without `toSelectedBones` the influences are the whole skeleton
  of each joint named, from the first joint above it down, through groups.
  A bind pose lists the nodes above each joint before it. It
  stores the bind matrices, the mesh's world matrix in `geomMatrix`, 4 in
  each `dropoff`, `bindMethod` 1 and `useComponentsMatrix` on, and uses the
  bind pose its joints are in, or makes one, `bindPose<n>`, with their
  `xform` matrices, their world matrices in `bindPose` and `bindPose` on.
- `pointConstraint -query` and the like take a constraint or what it
  constrains. With no other flag, or with `-name` or `-maintainOffset`, they
  answer the name of the constraint, and nothing on a node that has none.
- `ikHandle` puts a handle at the end joint, its `poleVector` twice the
  unit vector from the line of the chain's ends to its second joint, in
  the world, for the rotate plane solver, `rootOnCurve` on, an effector
  `effector<n>` under the joint before the end, hidden, its translation
  and offset parent matrix driven by the end joint's, and selects the
  handle. It makes the solver node it uses if the file has none, connected
  to the `ikSystem`. An effector's `handlePath` is named without index, as
  `instObjGroups` is.
- `poleVectorConstraint` drives the handle's `poleVector` with the
  targets' position less the start joint's (`pivotSpace` from its parent
  matrix, `constraintRotatePivot` from its translation), in the axes of
  the handle's parent.
- An aim constraint turns its aim vector onto the direction from the driven
  node's rotate pivot to the targets' weighted rotate pivots, in the driven
  node's parent space, by the shortest turn. It then turns about that
  direction by the shortest turn that brings the turned up vector onto the
  world up, both taken square to the direction, a half turn about the
  direction when they point apart. The world up comes into the parent space
  as a normal does, through the transposed inverse of the parent inverse
  matrix. It is the scene's up axis for `worldUpType` scene, from the
  driven node to the up object for object, the world up vector turned by the
  up object for objectrotation, the world up vector for vector. With none
  there is no second turn, the aim vector takes the shortest way and
  nothing turns the node about it. The joint orient is taken out last. The angles are those of the two sets that give
  the rotation in its rotate order whose angles add up to less in absolute
  value, the first set when they add up the same. The first set takes the
  middle angle from its sine and the length of the rest of its row, the
  second adds or takes a half turn to the outer angles, without bringing
  them back within a turn, and takes the middle one from a half turn.
- A constraint reads more of a joint. Of a driven joint, the orient, parent
  and aim constraints take the joint orient (`constraintJointOrient`), the
  orient and aim ones its inverse scale too, and a scale constraint the
  `segmentScaleCompensate` of a joint whose inverse scale is connected,
  whatever it is under. Of a target joint, the
  orient constraint takes the joint orient, the parent constraint also its
  inverse scale and `segmentScaleCompensate`. Maya saves those connections
  after the others of each side, but the scale compensation, which comes
  first. The joint orient of a target turns after its rotate, that of the
  driven joint is taken out of the result. An orient constraint scales
  what is above the target, in the driven joint's parent, by the inverse
  scale of the driven joint before it reads the rotation. A parent
  constraint takes the scale a target joint does not follow out of what is
  above it, once for the rotation and twice in the frame it keeps its
  translate offset in. A scale constraint multiplies by the scale Maya
  splits the parent inverse matrix into, and leaves that out for a joint
  that follows no parent scale.
- `parentConstraint -maintainOffset` stores as the rotate offset the angles
  whose sum is smallest of the node's rotation over the target's, with the
  joint orient and the inverse scale of a driven joint left in, so a joint
  under a scaled joint does not keep its rotation exactly.
- Maya composes a rotation then another, an aim constraint's offset then its
  aim, into the set of angles nearer the sum of their angles, each angle
  first moved by whole turns to within a half turn of that sum. So an aim
  constraint gives angles past a half turn, 360 or 370 degrees. Its
  `maintainOffset` offset is the composition of the node's rotation and the
  inverse of the aim, chosen the same way.
- A constraint Maya makes connects its outputs, then the driven node's
  plugs, then the targets, the order `listConnections` keeps.
- With no object, a constraint command takes the DAG nodes selected, the last
  one the node to constrain. A single node raises `RuntimeError` "Target list
  was empty or contained no valid targets.", and an edit of nothing "Invalid
  Object.". `poleVectorConstraint` first checks that the last one is an IK
  handle.
- `cluster` makes the deformer, a handle `<name>Handle` with its pivots at the
  middle of a box, and a `clusterHandle` shape whose `origin` is that point,
  then the original shape, and selects the handle. Of some vertices, it names a
  component tag after itself in the original's `componentTags` and in its
  `componentTagExpression`. A name `clusterHandleShape` starts with, as `c` or
  `cluster`, gives the node the name `<name>HandleCluster`, while the command
  answers the name asked and the tag has it. With some points and a name of one
  letter, Maya 2025 raises `RuntimeError` "Problems occurred with dependency
  graph setup." and Maya 2022 makes the cluster.
- `polyColorSet -create` adds a set named in `clst`, makes it current and
  writes no representation for RGBA, `-delete` drops the name and keeps
  the representation, `-copy` takes the representation. `polyUVSet
  -create` adds a name, `-copy` the UVs and each face's `mu` line, in place
  of those a set it names has, `-delete`
  removes the element and its `mu` lines but leaves the size of `uvst`,
  and refuses the first set. A `.mb` holds the names, UVs and face ids in
  its `MESH` chunk too.
- `lattice` makes an `ffd`, a `<name>Lattice` transform with a `lattice`
  shape whose points span -0.5 to 0.5, s first then t then u, and a
  `<name>Base` transform with a `baseLattice` shape, then the original
  shape, and selects the lattice. With `objectCentered` both transforms
  take the box of an object in its own space, times its world matrix, split
  into translation, rotation and scale. Else they sit at the origin, and
  `scale` and `rotation` turn the lattice alone. The box of an object
  counts the corners of the box of every visible shape under it, locators
  too. A flat box is made 0.001 centimetres thick in Maya 2025, 1e-12 in
  Maya 2022. The shape's world matrix and output go to the deformer's
  `deformedLatticeMatrix` and `deformedLatticePoints`, the base's world
  matrix to `baseLatticeMatrix`. With `outsideLattice` 1 Maya also writes
  an `outsideFalloffDist` it never set, which `scene.cmds` leaves out.
- `skinCluster` gives an influence `(1 / distance) ^ dropoffRate`, the distance
  from the vertex to its bone, the line to its child joint. `bindMethod` 0
  keeps the `maximumInfluences` strongest. `bindMethod` 1, the default, starts
  from the closest joint, then takes its children, then its parent. The nine
  channels of the transform are locked, and `obeyMaxInfluences` is stored in
  `maintainMaxInfluences`.
- A bind connects every influence's `worldMatrix`, then every
  `lockInfluenceWeights`, then every `objectColorRGB`. Of influences as
  strong, the first wins a place under `maximumInfluences`. Influences that
  get no weight stay, and `weightDistribution` reads 0. `-recacheBindMatrices`
  changes nothing the file holds. A bind selects its first joint, and raises
  "already connected to a skinCluster" for a shape that has one.
- A deformer made on a mesh other deformers deform goes after the last,
  whose output now feeds it, and takes the same original shape, or with
  `frontOfChain` before the first, which the original shape fed. No new
  original shape is made. `deformer -query -geometry` names the mesh at the
  end of the chain. When several shapes take the output of the last deformer,
  as those `duplicate -inputConnections` makes, it names each with the index
  of that output over again, the second shape connected first.
- `reorderDeformers` puts the second deformer just before the first. One that
  is before it already stays, Maya 2025 says nothing of it, Maya 2022 raises
  its bare command error. The same deformer twice raises "Specified deformers
  should not be the same.", another node "ta is not a deformer.".
- A blend shape made after another deformer gets `deformationOrder` 1, and
  the moves of its targets are taken from the shape it gets, not from the
  original shape. `lattice` sets `local` when `ldivisions` is given only.
- `deltaMush` and `deformer -type deltaMush` connect the deformer as other
  deformers. `copySkinWeights` between meshes whose points match gives each
  vertex the weights of the same vertex, influences matched by name. Between
  others each vertex takes those of the closest point of the source in the
  world, both as deformed now. A point inside a face with no inner corner takes
  from every corner, by the sum of the cotangents of the two angles at the
  corner over the square of its distance, scaled to 1. On an edge it takes from
  the two ends by distance, and in a face with an inner corner from the three
  corners of its triangle. `-uvSpace` looks for the point in the UVs of two
  sets, and `closestComponent` takes the nearest vertex, the first of two.
- `polyColorPerVertex` on a mesh with no colour set makes `colorSet1`,
  RGBA, and makes it current. On the whole mesh each face corner gets a
  colour of its own, in face order. On some vertices each of their corners
  with no colour gets a new one and the others change in place. A vertex's
  colour is the mean of its corners' colours, summed and divided in 32 bit
  floats, black with alpha 0 when none has one. A `.mb` holds the colours
  in the `MESH` chunk and in `clst[n].clsp` records, a `.ma` in the
  records only. Maya gives faces the colours of the sets it has read, so
  the colour set records come before the faces in a `.ma` and before the
  `MESH` chunk in a `.mb`, which a `.ma` made of it keeps.
- `polyColorSet -delete` and `polyUVSet -delete` of the current set make the
  first set left the current one.
- A primitive made with no size is a centimetre wide, high and deep, or a
  centimetre in radius, whatever the scene's unit. A size given is in the
  scene's unit.
- `polyPlane`, `polyCube`, `polySphere` and `circle` make a transform
  named after `name`, or `pPlane1`, `pCube1`, `pSphere1`, `nurbsCircle1`,
  and its shape with `Shape` before the number, select the transform and
  return it, with the creator node `polyPlane1`, `polyCube1`, `polySphere1`
  or `makeNurbCircle1` whose `output` or `outputCurve` makes the shape's
  geometry, unless `constructionHistory` is off. The creator holds the
  flags given, nothing else. A mesh shape gets `visibleInReflections` and
  `visibleInRefractions` on, `map1` as its UV set and current one,
  `displayColorChannel` Diffuse, the collision multipliers 0 1 1, a
  `normalType` 0 below its own limits, and joins the initial shading group.
  With no history it also stores its component tags, UVs and mesh, in that
  order. A curve shape gets `tweak` on with history, its curve without.
  Points are 32 bit floats. A plane's x and z come from its sizes in 32 bit
  floats, `-size / 2 + i * (size / n)`, before it turns to face its axis,
  half a turn about x for -z leaving a sine of pi. Its UVs are `i * (1 /
  n)`, or with `createUVs` 2 the plane's proportions times that, its tags
  `back`, `front`, `left`, `right` and `rim` name its border edges. A cube
  of one subdivision has fixed corners, edges, faces and tags, `back`,
  `bottom`, `front`, `left`, `right` and `top`, and one UV layout per
  `createUVs`. A sphere has rings of points from the bottom up and a pole
  at each end, quads then triangles to the bottom and top poles, edges
  smooth across rings when it has more than 12 subdivisions in height and
  across columns when it has more than 12 around, UVs summed step by step
  in 32 bit floats, a UV per pole triangle, or one per pole with
  `createUVs` 1, and no tags. Its points come from 32 bit float math Maya
  rounds otherwise. A circle of degree 3 is periodic, its control points
  at `3 r / (2 + cos(2 pi / n))` from the center from a quarter turn less
  one section, one of degree 1 an open polygon on the circle from a
  quarter turn, its knots its corners' distances along it.
- `filterExpand` keeps the objects and components of the kinds its masks
  name, each component on its own unless `expand` is off, named by their
  transform, or with `fullPath` components by their shape's full path.
- `polyEvaluate -uvSetName` of a set the mesh lacks answers for the current one.
- `polyEvaluate` with several counts answers them by flag. The counts of
  several meshes add up, and what is no mesh is passed over. A curve shape
  tells its `degree`, `spans` and `form` from its curve.
- `setKeyframe -insert` between keys gives the new key the curve's value
  and slope there, fixed tangents whose x is the time to the key before or
  after, and makes both tangents of the keys around it fixed, so the curve
  keeps its shape. Before the first key or after the last it adds a key
  with the curve's value and the tangents of new keys, and fixes the far
  tangent of the key that was at the end. At a key it does nothing and
  returns 0. The tangent out of the key before and the one into the key
  after come out with a length of 1, a stepnext tangent, which has no
  length, flat. A step or stepnext tangent out of the key after stays.
  Where the key before steps out (`step`, `stepnext`), the new key holds
  the value of the step, takes a spline tangent in and the stepped type
  out, only the tangent into the key before gets fixed, and the tangent
  out of the key after unless it steps. The inputs of a curve of no time
  count as they are, with no frame rate.
- `joint -edit -orientJoint xyz` turns a joint by its joint orient so x
  aims at its child joint and y leans to the world axis of
  `secondaryAxisOrient`, or an end joint to the world's axes, and gives
  its child the joint orient and translation that keep it where it was.
  With `children` it goes down the joints in turn. Maya skips a joint that
  has rotations, and does nothing when a child joint has, with a warning.
- `joint` flags `-angleX`, `-limitX`, `-limitSwitchX` and `-stiffnessX` set
  `rotateX`, the two limits with their switches, the switches alone, and the
  stiffness held between 0 and 100. `-degreeOfFreedom xy` locks `rotateZ` and
  unlocks the others. `-edit` changes the first joint named only. `-position`
  moves what is under the joint along, `-component` leaves it in place.
- `camera` refuses a value out of its bounds ("Out of bound value for
  focalLength."), where `setAttr` goes by other limits. The focal length and
  the apertures have to give a field of view of 0.01 radians or more and at
  least 0.055 less than a half turn, the near clip plane is before the far one,
  the shutter angle goes from 1 to 359, and the center of interest, the lens
  squeeze, the orthographic width and the camera scale are above 0. The text
  calls each film aperture by the name of the other one.
- `ikHandle` with no `-endEffector` takes its ends from the selection. One
  joint is the end, and the chain starts at the topmost joint above it or at
  `-startJoint`. Two joints are both ends in either order, whatever
  `-startJoint` says. With `-endEffector` the selection does not count. The
  chain goes through transforms between joints, but the effector is made
  under the parent of the end, which has to be a joint. Most of its failures
  leave nothing selected.
- Deleting an IK solver deletes the handles that use it and their effectors.
- `ikHandle -setupForRPsolver` and `-snapHandleToEffector`
  change nothing of a handle at rest. `-edit -disableHandles` sets the
  `ikBlend` of a handle to 0, `-enableHandles` to 1.
- A bind joins the bind pose its joints are members of while they stand as it
  holds them, when another skin cluster uses it, and makes another one else.
  The new one takes the place of the bind poses of those joints no skin cluster
  uses, which go. A pose takes each joint after the nodes above it, and keeps
  in `global[n]` whether it only holds the node, true for those above the
  joints bound, false for the joints. It holds itself the matrix of a node that
  has no `bindPose`. When one of the nodes it takes is in another bind pose, it
  holds the matrices of them all and connects the `bindPose` of none, but for
  `-addInfluence`, which connects that of the joint it adds.
- `delete -constructionHistory` of a skinned mesh unlocks the transform its
  bind locked. That of a skinned curve or surface stays locked.
- `skinCluster -unbind` takes the cluster and its bind pose away, puts the
  points of the mesh back at rest, keeps the `Orig` shape and unlocks what the
  bind locked.
  `-unbindKeepHistory` turns the cluster off and keeps it with its weights.
- `skinCluster -edit -dropoffRate` with `-influence`, or
  `-maximumInfluences` with `-obeyMaxInfluences`, spread the weights again by
  distance as a new bind does. A dropoff goes from 0.1 to 100.
  `-removeUnusedInfluence` cannot go with `-addInfluence`.
- `skinPercent -transform "" -ignoreBelow 0.1 -query` lists the influences of
  a weight of 0.1 or more.
- `copySkinWeights -mirrorMode YZ` gives each vertex below 0 along x the
  weights of the one across, with each influence turned into the one across by
  its place, its label (left for right) or its name. `-mirrorInverse` goes the
  other way.
- `blendShape -edit -remove -target` takes the target, its weight and its
  alias away, and `-geometry` gives the blend shape another shape or takes one
  from it. `-resetTargetDelta` leaves a target a shape gives as it is.
- `cluster -weightedNode` deforms by a transform of the scene in place of a
  handle. `-after`, `-frontOfChain` and `-parallel` exclude each other. A
  deformer whose name starts with a digit or holds other characters raises,
  where other commands change the name.
- `matchTransform` gives nodes the world translation, rotation and scale
  of the last node, those its flags pick, or with `-pivots` puts their
  pivots where its pivots are in the world.
- `listCameras` gives camera transforms by name. `camera -startupCamera`
  is true for the cameras files make as shared nodes.
- `ls -intermediateObjects` keeps the nodes outside the DAG and the
  intermediate shapes.

### Other nodes commands make

Measured in Maya 2022 and 2025 on the fixture `flags`, whose cases have the
answers.

- `shot` makes `sequencer1` with the first shot, and a `trackInfoManager` with
  one element per track, both connected to `sequenceManager1`. A shot holds its
  camera range (`startFrame`, `endFrame`), its first frame in the sequence and a
  `scale` that gives the last one. It goes to the first track free at its time,
  from its own up. The sequencer keeps the range of its shots.
- `shot -linkAudio` trims the sound to the shot. Its `offset` is the first frame
  in the sequence, its `endFrame` the one after the last, its `sourceStart` 0
  and its `sourceEnd` the number of frames. Later edits keep `sourceStart`, and
  `sourceEnd` then goes no further than the end of the file or its own value,
  the larger. A shot made with `linkAudio` only takes the sound when
  `currentCamera` is given too.
- A shot made with no name keeps the one it got in `shotName`, which a rename
  leaves. A `scale` of 0 or less changes nothing.
- `uvLink` puts a `uvChooser` between a mesh and the placement of a texture,
  `uvSets[n]` taking the name of the set of each mesh.
- `createRenderLayer` numbers the layer through `renderLayerManager.rlmi[n]`,
  and connects `renderInfo` to the `renderLayerInfo` of its nodes. It takes the
  nodes under the ones named too.
- `dagPose -save` stores the world and local matrices of the nodes and connects
  them as the bind pose of a skin does. It takes the whole hierarchy the node
  is in, from its root and depth first, or with `-selection` the nodes named
  only, those above them held with `global[n]` on. `-query -members` leaves out
  the nodes held. `-query -bindPose` of a node gives the bind poses of those
  above it after its own, the nearest first.
- `imagePlane` under a camera is a child of the camera's shape. Its size is that
  of the image, 100 pixels for a unit, or 10 by 10 with no file. Maya answers
  the pixels of the image for a `coverageX` or `coverageY` of -1. Its
  `colorSpace` is `Raw` for `.exr`, `.hdr` and `.tx` files, `sRGB` otherwise.
- `softMod`, `nonLinear` and `cluster` make a handle whose world matrix places
  the effect. A `softMod` whose name starts `softModHandleShape`, as `so` does,
  takes the name of its handle and `SoftMod`, as a `cluster` does. The handle
  of a `nonLinear` is as large as the box of its shapes and turned as the first
  one, in Maya 2025 only when the whole shape is named. Its settings are
  attributes the file adds to the node (`addAttr`), each connected to the same
  one of the handle's shape.
  The flags of `nonLinear`, `softMod` and `wire` go past the limits of their
  attributes, those of `tension` are brought within 0 and 1.
  Sizes given to them are centimetres in a scene of any unit. Maya 2022 gives a
  `softMod` no `originalGeometry`, and `nonLinear` makes the handle before the
  deformer.
- A `nonLinear` and a `softMod` go with the transform of their handle, a
  `softMod` with its shape too. A `nonLinear` goes once it deforms no shape
  left, and takes its handle along.
- A `wire` goes with the last curve that bends it, and its `BaseWire` curves
  with it, their transforms too when nothing else is under them.
  `delete -constructionHistory` of the mesh leaves them.
- `wire` copies each curve as a hidden `BaseWire`, at rest, and connects both.
  A mesh given for a curve takes an index and bends nothing. An edit of a wire
  makes the base wires of the new curves, then stops with no error at a value
  asked that is locked or connected, before the curves are connected.
- `gravity` of a mesh makes a `geoConnector` that gives the field its points.
- `cacheFile -attachFile` makes a `cacheFile` node named after the cache,
  played by `time1`, whose `isHistoricallyInteresting` goes to 0, with the
  folder in `cachePath`. `cacheFileCombine` puts a
  `cacheBlend` between it and what it drives, one weight per cache, named
  after it. Connecting a cache to a blend plays it alone.
- `transferAttributes` goes after the deformers of the target. The meshes it
  reads are in `source`, the last named first, and the original shape of the
  target stays as `<shape>Orig`.
- `sculptTarget -target n` stores n in `sculptTargetIndex`. `-regenerate` makes
  a mesh of a target whose shape is gone and connects it. Its transform goes
  under the world with the values and the added attributes of the one of the
  deformed shape, without locks.
- `blendShape -flipTarget` gives each point the move of the one across, and only
  works with `edit`. It takes several targets at once, those whose shape is
  there too. It stores their moves then and lets go of their shapes.
- `bakePartialHistory` stores what the nodes before the deformers give in the
  original shape and deletes them. The deformers stay.
- `normalConstraint` aims along the normal of the nearest point of a mesh,
  between the normals of the face's corners, and `tangentConstraint` along a
  curve. Several targets add up by weight. `pointOnPolyConstraint` holds a place
  by its UVs in `targetU` and `targetV`.
- A constraint is found by the plugs it drives, wherever it is in the scene. A
  command given one node that has a constraint of its type answers that
  constraint and adds no target. `name` and `offset` are still set.
- `parentConstraint` and `pointOnPolyConstraint` blend with the constraints that
  move a node or with those that turn it. On a node that has both they raise
  `RuntimeError` "Object is already connected.", whatever `skipTranslate` and
  `skipRotate` say. The other types raise it when a constraint drives one of
  their plugs.
- A constraint to transforms passes over what is not in the DAG, and raises
  "Target c not valid. Targets must be of type transform." when the node to
  constrain is a shape or components of `c`.
- `shot` trims its sound each time one of its times changes. The sound starts
  and ends with the shot in the sequence, within what its file lasts.
- A shot with no `sequenceStartTime` starts at the first frame of 24 frames per
  second, 1.25 in a scene of 30. A `sequenceEndTime` before the start in the
  sequence changes nothing.
- The `width` and `height` given to `imagePlane` are in centimetres in a scene
  of any unit.
- `circle` and `cylinder` of degree 3 have 4 sections at least, those of
  degree 1 have 3.
- `listHistory` of a mesh stops at the handle of a deformer. The layers the
  handle is in are not part of it.
- The file of `deformerWeights` lists, for each influence, the points whose
  weight differs from the default by more than `weightTolerance`, in numbers
  4 characters wide at least. An import gives every other point the default, and
  scales nothing to 1. Of several influences of one name the first takes the
  weights.

### What deformers give

Measured in Maya 2022 and 2025 on `points` and `rig`. Points are in
centimetres, `p` is a point of the geometry a deformer takes.

- A deformer moves the points of its set or its component tag,
  by its `envelope`. One whose `nodeState` is 1 gives what it takes.
- `skinCluster` sums, over the influences, the weight times `p` through
  `geomMatrix`, `bindPreMatrix` and `matrix`, then goes back through the
  inverse of `geomMatrix`. Weights that do not add up to 1 are used as they
  are but with `normalizeWeights` 2. A point with no weight stays.
- With `skinningMethod` 1 it scales first, by the weighted sum of the scales,
  then turns and moves by the sum of the influences as dual quaternions, each
  taken on the side of the sum of those before it. With
  `dqsSupportNonRigid` an influence scales about itself, else about the
  origin. Method 2 goes from the first to the second by `blendWeights`.
- `blendShape` adds each target's moves times its weight, the envelope, and
  the `targetWeights` of the point. `baseWeights` count in Maya 2022, Maya
  2025 leaves them out. Between two in-between shapes the moves are mixed by
  the weight, past the last one they go on. With `origin` 0 the target is
  read in the world.
- An in-between is an item of its target, `5000 + weight * 1000`, named in
  `inbetweenInfoGroup` with its interpolation curve. `blendShape -inBetween`
  with `n` targets puts them at `k / n`, rounded to three decimals.
- A target mesh that is deleted or disconnected leaves its moves in
  `inputPointsTarget`, as 32 bit floats, and the vertices moved in
  `inputComponentsTarget`.
- `cluster` moves a point by its handle. A weight takes part of the scale, of
  the rotation, by its axis and angle, and of the translation, and of
  `rotatePivotTranslate` and `scalePivotTranslate` by the square of the
  weight.
- `ffd` weighs the lattice points around `p` by Bernstein polynomials, over
  the whole lattice or `localInfluence` points a side. `outsideLattice` 0
  leaves the points out of the lattice, 1 moves them all, 2 fades over
  `outsideFalloffDist`, and moves them all when it is 0.
- `delete -constructionHistory` of a deformed shape stores the points it
  shows and the rest of the original mesh, its component tags by name. The
  deformers, their handles and the original go, joints and the bind pose
  stay. A skin cluster leaves translate, rotate and scale of the transform
  unlocked.
- When one of several meshes of a deformer loses its history, the deformer
  stays. Maya 2022 deletes the original of that mesh, Maya 2025 leaves it
  connected to the deformer.
- Deleting a deformer connects what it took to what it fed. A `cluster` goes
  with its handle, an `ffd` with its lattice but not with its base, and a
  lattice and its base with their `ffd`. A transform left with nothing under
  it goes with its shape, but a locked one.
- `cluster` and `lattice` of several objects or of a group deform each shape
  in turn, but a shape that is hidden itself. The tags a mesh has move to
  its original. With nothing selected they have no geometry and are at the
  origin.
- The handle of a cluster is at the middle of a box in the world, and a
  lattice around several things or around components is that box. Components
  count by the points they touch, a shape by the corners of its own box, a
  transform by those of the box of what is visible under it, `boundingBox`
  as `group` and `xform` nest it. One of several transforms counts by its box
  in the space of its parent instead. A hidden transform is its own origin.
- The component tag of a deformer holds the components as they were named,
  `vtx`, `e` or `f`, the kinds in the order first named, the numbers of each
  sorted, UVs and face corners as their vertices. All the vertices are
  `vtx[0:7]`, not `vtx[*]`. A tag of several kinds deforms the points of its
  first kind only.
- The points of curves, surfaces and lattices are named by a component tag as
  vertices are, `cv[0:3]`, `cv[0:4][0:4]`, `pt[0:1][0:2][0:1]`. Moving points
  of a shape with a history writes them in its `controlPoints`, added to what
  the history gives, and a deformer made after takes them through a `tweak`
  node.
- A connection into `controlPoints[n]` gives the place of the point of a curve,
  a surface or a lattice with no history, each axis connected in place of the
  stored one. On a shape with a history, and into `pnts[n]` of a mesh, it gives
  what is added to the point, in place of the tweak stored. The first deformer
  made on the shape moves these connections to its `Orig` shape.
- `cluster -edit -geometry` and `deformer -edit -geometry` add a shape at the
  index after the highest used, `deformer -edit -remove` connects what fed it
  to what it fed and keeps its original. The first also writes the world
  matrix of the shape in `geomMatrix`.
- `percent` writes `weightList[n].weights[v]` as 32 bit floats and answers 1
  for a vertex with none.
- `deltaMush` smooths the points `smoothingIterations` times. Each time a
  point moves by 0.9 times `smoothingStep` of the way to the mean of its edge
  neighbours, each weighted by its rest distance to the power of
  `-distanceWeight`. `pinBorderVertices` keeps those of a border. Of each move,
  the part along the normal loses `inwardConstraint` of it when it goes
  inwards, `outwardConstraint` when it goes outwards. `displacement` then puts
  back what the same smoothing takes off the rest shape, in the frame of an
  edge, the normal and their cross product, times `scale`. The envelope and
  the weights mix the result with the points taken. The rest shape comes from
  `originalGeometry`, or is what the deformer takes when nothing is connected
  there. Points agree with Maya's within 1.2e-6.

### What utility nodes give

Measured in Maya 2022 and 2025. Most nodes compute in 32 bit floats, each
step rounded, the matrix and quaternion nodes in 64 bit ones.

- `multiplyDivide` gives 100000 when it divides by 0. `condition` takes two
  terms for equal within 1e-5. `clamp` takes at least the minimum, then at
  most the maximum. `setRange` gives the maximum when `oldMin` equals
  `oldMax`.
- `plusMinusAverage`, `addMatrix` and `wtAddMatrix` with no element give
  zeros, `multMatrix` the identity. An element missing from `blendTwoAttr`
  counts as 0.
- `remapValue` takes its keys by position, the first of those at one
  position. Its smooth interpolation is half a cosine, its spline a Hermite
  curve through the keys around, within 1e-6 of Maya's.
- `vectorProduct` leaves a point through a matrix as it is, whatever
  `normalizeOutput` says.
- `decomposeMatrix` gives its quaternion with `w` positive. `quatInvert`
  of a quaternion of no length gives no number.
- `choice` gives the input its selector picks, or the last one before it.
- The mathematics nodes, in Maya 2024 and later, were measured in Maya 2025.
  `divide`, `modulo`, `log` and `asin` give 0 where there is no result, and
  `acos` half of pi. `round` goes away from 0 at a half.

### What expressions give

Measured in Maya 2022 and 2025 with one expression per rule.

- Attributes, `time`, `frame` and what functions return are floats. Numbers
  written without a point and what comparisons give are integers. `5 / 2` is
  2, a division of integers goes toward zero and `%` keeps the sign of the
  first number. An integer past 32 bits does not wrap.
- `a ? b : c` has the type of the branch taken, `(1 ? 1 : 2.5) / 2` is 0.
  A function given one fails when the expression runs, but for `int` and
  `float`, and every plug then keeps its value.
- `if`, `while`, `for`, `do` and `? :` take the whole part of a number, 0.5
  is off. `!`, `&&` and `||` take the number itself, 0.5 is on.
- `int $x` cuts what it is given, a variable with no type takes that of its
  first value, and one declared with no value starts at 0. A block has its own
  variables. `+=`, `-=`, `*=` and `/=` turn the right side into the type of the
  variable first, so `int $x = 5; $x *= 1.5;` leaves 5. On an attribute they
  count in floats.
- `sin`, `cos` and `tan` take radians, `sind`, `cosd` and `tand` degrees. An
  angle comes in degrees through its `unitConversion` node, in radians with
  `-unitConversion none`. `deg_to_rad` multiplies by 0.01745329 and
  `rad_to_deg` by 57.29578. `gamma` is the logarithm of the gamma function.
- `clamp(low, high, v)` looks at `high` first. `linstep` and `smoothstep` give
  0 up to their first number, and past it 1 when it is above the second. With
  two equal numbers they give 0.
- A vector where a number is asked is its length, a number where a vector is
  asked spreads to its three parts. `*` of two vectors is their dot product and
  `^` their cross product, `+`, `-`, `/` and `%` go part by part. `==` compares
  the parts, `<` and `>` the lengths. `$v *= $w` gives the dot product, spread
  to the three parts.
- An attribute set to a number with a fraction rounds it when it is an integer
  or an enum, a half away from zero, and a boolean is on from 0.5.
- A text that ends too soon or has a sign out of place, as `b.tx = (1;`,
  raises `RuntimeError` and makes no node, and so does `return`. A last
  statement needs no `;`. The error tells the place, "Line 0.10: Syntax
  error", as the line from 0 and the column where the word that is wrong ends,
  in the text put in braces with a `;` added when it lacks one. Past the first
  line the line itself is told before.
- An expression that fails, as by a division by 0, and one that does not set
  an output leave the plug at the value it had in the session. A variable read
  before it is set holds what the memory held.

### Points and boxes of shapes

Measured in Maya 2022 and 2025 on the fixtures `points`, `geometry` and
`transforms`.

- `reverseCurve` and `reverseSurface` turn the points and the knots around,
  the ends of the knots kept. `-direction` 0 turns along u, 1 along v, 2 along
  both, 3 puts u in place of v. `closeCurve` without `-preserveShape` repeats
  the first points at the end of an open curve, as many as its degree, and
  opens a periodic one by leaving its last spans out.
- A UV a mesh lacks is passed over, and one with faces and no UV still answers
  `map[0]`. A colour set a mesh lacks raises "Specified color set does not
  exist on the polygonal object", and Maya's bare command error in
  `currentColorSet`.
- `polyEditUV` scales, turns, then moves the UVs of the current set, in 32
  bit floats, whatever `-uvSetName` says. `polyMoveVertex` with no history
  puts the tweaks of the mesh into its points and moves vertices along
  their normals in the world, those of the faces around by their angles. It
  adds the vertices to the selection, in place of other parts of the mesh.
- A camera's own box reaches from -0.215, -0.34 and -2 to 0.361, 1.106 and
  1.886 centimetres, and further to hold its film gate, all scaled by its
  `locatorScale`. The box of a cluster handle reaches half a centimetre from
  its `origin` along each axis.

- `pointPosition` gives a point in the world, with `-local` in the shape's
  own space, tweaks added. The tweaks of a lattice, `controlPoints`, are in
  the scene's unit, its points are not. A curve, a surface or a lattice
  whose history is deleted takes its tweaks in its points and stores neither
  `tweak` nor `controlPoints`: Maya finds no point in a curve that stores
  both its points and tweaks with `tweak` off. A periodic curve's `cv[i]`
  counts its points once, Maya answers the last one past them. A surface's
  points in a file run along v first, the points a periodic surface repeats
  included.
- `exactWorldBoundingBox` takes each shape's own box to the world corner by
  corner, so a turned box is wider than its points. With
  `-calculateExactly` Maya takes the points themselves only when the y axis
  of the shape leans towards the z axis of the world, which is when cell 6
  of its world matrix is above 0. That held for 391 of 400 random
  placements of a cube. The 9 others have a negative cell 6 and still give
  the points, each with cells 0 and 1 negative and cell 5 positive, where
  other placements give the corners. Those placements are refused.
  A locator keeps its own size about its placed centre. Intermediate
  objects count, `-ignoreInvisible` leaves
  them out with what is hidden, a hidden parent included. A box of no
  point is `1e20` centimetres the wrong way round, in the scene's unit.
  Transforms with no shape add nothing.
- `xform -boundingBox` builds the box level by level: each child's box in
  its parent through the child's matrix corner by corner, which leaves out
  the offset parent matrix. A child that does not inherit its parent's
  transform counts where it is in the world. With `-worldSpace` the node's
  box goes through its world matrix, else through its matrix. Hidden nodes
  and intermediate objects add nothing, a transform with nothing under it
  counts as its origin, and so does a hidden node asked itself. The box
  of a joint among the children of a node is the box of what is under the
  joint, taken to its parent, then widened to reach 0.866 of the joint's
  `radius` about its center, in centimetres whatever the unit, then to
  hold the joint's own place. So a joint with nothing under it gives a
  cube about itself, and one with a child joint reaches from its own
  place to past the child. `xform -boundingBox` of a joint itself leaves
  the last two steps out, the `boundingBox` attributes have them.
- The box of a curve is the box of its control points in `xform`, and of
  the points of its spans written as Bezier segments in
  `exactWorldBoundingBox`. A surface gives the points of its Bezier patches
  there, and in `xform` and the `boundingBox` attributes its control points,
  until something asks for its exact box, which they give from then on. A
  locator gives its `localPosition` plus and minus its
  `localScale`, a base lattice a unit cube, a lattice its points. Maya
  reads the local scale in centimetres as a number of the scene's unit, so
  a new locator in a scene in millimetres, whose local scale shows 10,
  has a box 1 millimetre about its position, and the commands answer so. A
  `gpuCache` whose file Maya cannot read gives no point.
- `polyEvaluate -area` is the length of the vector area of each face, in
  square centimetres whatever the unit, `-worldArea` the same in the world.
  `-boundingBox` takes the mesh's box to the world corner by corner, an
  empty mesh gives zeros. Component counts count what is selected, the
  components given must exist.
- `polyListComponentConversion` writes consecutive indices as one range,
  and answers nothing for an intermediate object. `-toVertexFace` of a face
  goes around the face. A component past the last of its kind is no object.
  Each kind of component named is converted on its own. The result is what
  the components touch. With `-internal` it is what touches nothing else of
  the mesh, with `-border` the rest of what is touched, and an edge of one
  face is on the border. Both raise `RuntimeError` "Cannot combine -inside
  and -border". A mesh named whole gives `box.vtx[*]`, or
  `box.vtxFace[*][*]`. `-fromVertexFace` alone keeps the other kinds too.
- Maya reads a `.ma` mesh's `.ccls` before the colour sets it names, so the
  current colour set falls back to the first one. The `.mb` keeps it.
- `group` goes under `-parent`, the world, or the closest node above
  all its nodes, the world when there is none, with `-relative` too, and
  moves them under it in the order given. Its pivots go to the center of
  the box its nodes have once under it, built as `xform -boundingBox`
  builds a child's box, so a node grouped with its parent no longer counts
  in the box of its parent. Hidden nodes have no part in the box, and a
  group of hidden nodes only keeps its pivots at the origin. A node that
  does not inherit its parent's transform gets the values of one that
  does, which moves it in the world unless what is above the group is at
  the origin. `parent` leaves the values of such a node as they are.
- `group` gives a joint a translate, a rotate and a scale again, even
  where nothing above it moved: those of its matrix under the group, the
  scale multiplied by the inverse scale the joint is given, and no shear.
  So a joint whose inverse scale is not 1, or whose new place needs a
  shear, moves in the world, and the box of the group is that of the
  moved joint. The inverse scale stays connected as it was.
- `xform -centerPivots` puts the scale pivot at the center of the node's
  box in its own space and the rotate pivot where the scale and shear take
  that point, the pivot translations keeping the node in place.
  `xform -worldSpace -translation` and `-rotation` set what the node gets
  in its parent to land there.
- `move` puts the node's translation at a place in the world, `-relative`
  moves it by an offset in the world, one axis with `-moveX`, `-moveY` or
  `-moveZ`. A relative `rotate` turns about the axes of the parent, or of
  the world with `-worldSpace`, its angles in the node's rotate order. A
  `rotate` or `scale` of a node with no parent sets the values, or adds
  and multiplies with `-relative`.
- `move`, `rotate` and `scale` of the control points of a curve or a
  surface (`rope.cv[1:3]`, `rope.cp[*]`, `sheet.cv[0:1][2]`) change the
  points the shape stores, not tweaks. A surface's `cv[u][v]` counts the
  points of a periodic direction once, and the points it repeats follow
  them. Those of the vertices of a mesh (`ball.vtx[*]`), one with a
  creator node too, leave the
  vertices and go into tweaks, `.pt[i]`, in 32 bit floats: the tweak the
  vertex had plus the move from where it was, or for a `move` to a place
  that place in 32 bit minus the vertex. Maya writes the tweaks of the
  vertices moved only, and leaves a vertex whose tweak is locked or
  connected where it is. A point several names give moves once, each shape
  about the pivots of its own transform. Absolute or relative makes no
  difference but to `rotate -worldSpace`. `scale` is about the scale pivot
  of the transform along the transform's own axes, along those of the
  world with `-worldSpace` and no `-objectSpace`. `rotate` is about the
  rotate pivot, a turn about the transform's axes that keeps lengths in
  the world, in xyz order. With `-worldSpace` it turns about the axes of
  the world, and with `-relative` too Maya reads the angles from the turn
  between the transform's world matrix and its inverse, scale and shear
  left in, for a turn about the transform's axes. `-pivot` gives another
  point, in the world. When a transform is named with the points, `move`
  takes the points from where the transform has put them and `scale` from
  where they were, in any order. `rotate` goes by the last place each name
  has, the points after a transform from where it has put them. `move` puts every point named at the place given,
  in the world or with `-objectSpace` or `-localSpace` in the shape's own
  space, and `-relative` moves them by an offset in the world, along the
  transform's axes with `-objectSpace`, or along those of its parent, the
  parent's scale included, with `-localSpace`.
- `parent` without `-relative` keeps the node's place in the world. Maya
  splits the matrix it needs into translation, rotation, scale and shear.
  The rotate comes of taking the rotate axis out of that rotation as xyz
  angles, keeping the angles nearest the sum, then written in the node's
  rotate order. Pivots stay at the same points of the node: the scale
  pivot as it is, the scale pivot translation what brings it back through
  the new scale and shear, the rotate pivot where they take its point of
  the node, the rotate pivot translation what brings that back through
  the rotation, and the translation that of the matrix.
- `parent` without `-relative` keeps a joint in place by its translate and
  joint orient, the rotate as it is, when what is above the joint changes
  by no scale or shear, to 1e-10. Otherwise Maya leaves the joint's values
  and puts a transform (`transform1`) between the joint and its new
  parent, with the translation, rotation, scale and shear that take what
  was above the joint to what is above it now. The scale of the old
  parent joint no longer drives the joint's inverse scale, that of a new
  parent joint does unless `-noInvScale`, a transform put between, or
  something else driving it. Maya works out the values before it connects
  the inverse scale, so a joint moved under a scaled joint whose scale it
  did not follow moves in the world. With `-relative` the values and the
  inverse scale connection stay as they are.

### What commands answer about references

Measured with references not loaded (`file -loadReferenceDepth "none"`). What
loading changes is in the next section.

- A file referenced twice gets a copy number, `{1}` for the second
  reference in file order. `file -query -reference` and `referenceQuery
  -filename` give it, `-withoutCopyNumber` drops it.
- `referenceQuery -isLoaded` is false, `-nodes` gives nothing and
  `-namespace` fails ("Cannot find the associated namespace") but for a
  reference made with a prefix, which gives `:`. Loaded, it gives `:ns`.
  `file -query -namespace` gives the namespace or the prefix either way.
- `referenceQuery -editStrings` shows one command per edit, in file order,
  the edits of the first section then those of the second. `-editNodes`
  lists the nodes each edit names and `-editAttrs` the attributes, a
  connection giving two of each.
- Only the edits of the group named like the reference are listed. Those on
  the references of the referenced file (`outer:aRN` under `outerRN`)
  belong to reference nodes Maya has once the file is loaded.
- A connection edit whose placeholder the file connects to nothing is not
  listed. Checked on production files with 666 edits, Maya 2022.

| Kind | Shown as |
|---|---|
| 0 | `parent -s -r "<node>" "<parent>"` |
| 1 | `addAttr -longName <long> -shortName <short><arguments> <node>` |
| 2 | `setAttr <node>.<attribute><arguments>` |
| 3 | `disconnectAttr -na "<source>" "<destination>"`, without `-na` when the edit has no flag |
| 4 | `deleteAttr "<node>.<attribute>"` |
| 5 | `connectAttr "<source>" "<destination>"`, the local plug being what the file connects to the placeholder, then `-referenceDest "<extra>"` and `-nextAvailable` when the edit and the connection have them |
| 8, 9 | `setAttr <node>.<attribute> -lock on ` and `-lock off `, with a space at the end |

A local DAG node goes by its full path and attributes by long name
(`|localLoc.translate`, `localSG.dagSetMembers`).

Numbers of a `setAttr` edit are stored in full and shown shorter, with six
decimals from one up and six digits below one (Maya 2025, the fixtures of
Maya 2022 agree):

| Stored | Shown |
|---|---|
| `1234567.89100000006146729` | `1234567.891` |
| `123456.7890123` | `123456.789012` |
| `33.33333333299999879` | `33.333333` |
| `0.9999999` | `1` |
| `0.66333335999999998` | `0.663333` |
| `0.0123456789` | `0.0123457` |
| `0.000123456789` | `0.000123457` |
| `1.2345677999999999e-05` | `1.23457e-05` |

Maya shows a whole number beyond 32 bits as another number (`1.5e15` gives
`-148258816`), and writes `123456789012` as `-1097262572` in the file
itself.

`referenceQuery -editCommand` keeps the edits of one command, `parent`,
`addAttr`, `setAttr`, `disconnectAttr`, `deleteAttr`, `connectAttr`, `lock`
or `unlock`. A lock edit shows as `setAttr` with `-lock` but is a `lock` or
`unlock` edit. While the reference is not loaded `-failedEdits` and
`-successfulEdits` give every edit, `-topReference` gives the reference
node itself, and `-dagPath` goes with `-nodes` alone, with `-editNodes` it
raises `RuntimeError`.

`-onReferenceNode` gives the edits one reference node holds, which tells those
of a nested reference made in the file above it from those of the scene.
`-showNamespace` off drops the namespaces of the names in the edits,
`-showDagPath` off their paths. A plug or a component stands for its node. The
flags that do not go together raise `RuntimeError` with the whole list of
flags, by short then long name ("One of these flags must be used:
'f/filename', ..."). Two names raise "Please specify a single node or file
name.".

### References loaded, edited and removed

Measured in Maya 2022 and 2025 on the scene `stage`, which references `prop`
twice, itself with a reference, and with throwaway scenes.

**Loading.** `ls` lists the nodes of the scene, then those of each reference
in the order they were loaded, then those of nested ones. A reference loaded
alone loads the references of its file that the file does not defer. When that
file is a `.mb` this holds the first time only, for a reference just made.
Loaded again it loads every one, but none when the reference was deferred or
left unloaded as the file that makes it was opened.
`loadReferenceDepth "topOnly"` loads none and `"all"` every one. Edits are made kind by kind, moves first, and an edit
about a node or a plug the file lacks goes back to the first section. An edit
finds its nodes by path, then by their last name when the path is not there,
so that a local node moved since still holds what was under it. Values on
default nodes and on nodes two files share are not taken from the referenced
file, connections to them are.

**Edits.** With the reference loaded, `referenceQuery -editStrings` shows the
edits of the files above first, then those of the referenced file on its own
references, then those made in the session. They are sorted by kind, 0 to 5
then the locks, group by group. Names are those the nodes have now, so an edit
of a referenced file names the local nodes above, from the namespace of its
reference node (`|:shelf|root|ctl.size`). A connection between two references
shows on both, one between a reference and one nested in it on both too.

- A value set on a referenced node is one edit per attribute, a compound of
  numbers as a whole (`-type "double3"`), or by child when a child is locked,
  connected or set alone. A keyable added attribute adds ` -k 1`.
- `addAttr` on a referenced node gives an edit of its value too, for numbers
  of every kind, none for a string, a matrix or a message.
- Breaking a connection of the file gives a `disconnectAttr` and a `setAttr`
  of the value the plug keeps. Making it again drops the value and leaves a
  `disconnectAttr` and a `connectAttr`.
- A value set back to the one of the file, or to the default, stays an edit.
- An attribute an edit adds goes with its edits. One of the file gives a
  `deleteAttr`.
- When a reference is unloaded, the number plugs of other references that it
  drove count as set, until those references are loaded again.
- `delete` of a referenced node does nothing and gives no error, `rename`
  raises `RuntimeError`. Locking a node leaves no edit. A referenced node
  cannot be parented to another referenced one, nor lose a parent its own
  file gives it.
- `connectAttr` into a plug the referenced file connects raises
  `RuntimeError` "... already has an incoming connection from '...' in a
  referenced file.", unless `-force`.
- An edit about a nested reference names a node by the path through the foster
  parent when it is about the reference itself, one nested in it or another
  top reference.
- `-lock on` shows on a plug a connection was made into while it was locked.

What a value edit holds, by the kind of plug:

| Plug | Edit |
|---|---|
| set over a curve or a constraint | the value with ` -av` while the plug holds it, for a child of a compound a line of its own after the compound (`rotateZ -av`). Once the plug is computed again the edit holds the computed value and no ` -av` |
| driven and never set | none |
| elements of a multi | `-s n` on a line of its own first when the multi has more than one element, inside the range when one range covers them all. Elements in a row make one range, by short names, but strings and `double3` which stay one by one |
| vertices moved (`pt[a:b]`) | `-type "float3"`, but when one range that does not start at 0 holds every element and all were set whole |
| made not keyable | ` -k 0`, with ` -cb 1` when shown in the channel box, only where it differs from the attribute's own state. An added attribute gives ` -k 1` or ` -cb 1`. The children of a compound come one by one after its value |

`-editNodes` names a parent outside the reference as the referenced file does
(`|..:node`) where `-editStrings` of a loaded reference says `|:node`. The
edits a referenced file holds about its own references keep the order they
have in that file, and the nodes of a nested reference the order of their own
scene. A plug that lost a connection of the referenced file keeps its place
in the plug order.

**Unloading.** Local nodes under referenced ones go under
`<refNode>fosterParent1`. An instance under one of them is added there, by
`parent -s -nc -r -add "|loc|locShape" "copy"` for a `copy` that waits under
the foster parent. Connections to referenced plugs become connections
to placeholders, numbered from 1. Maya makes the `sharedReferenceNode` at the
first unload, with one `sharedReference` connection per reference unloaded
since, and it goes with the last reference. Edits about nodes under a nested
reference name them by the path they have in the scene, those of the scene
about nodes that wait under a foster parent by the path through it.

`loadReference` with `-loadReferenceDepth "none"` unloads. A nested reference
loaded again is unloaded first, so that the `sharedReferenceNode` is made
then, and its nodes come last in `ls`. Its placeholders keep the values they
had. A value held over a constraint goes once a load or an unload changes the
connections it is computed from.

**Removing edits.** `file -cleanReference` and `referenceEdit -removeEdits` on
a reference that is not loaded leave the plugs its placeholders drove with
their value, and one on another reference counts as set. Removing the parent
edits puts the nodes of the scene that wait under the foster parent under the
world, the last one first, renamed when the name is taken, and the foster
parent stays. `cleanReference` and `-editCommand "setAttr"` leave them there.
Either of the two nodes of a parent edit picks it.

**Removing.** The connections of a loaded reference go, each plug keeps what
it was given, and no other node goes along. A reference that is not loaded, or
that holds local nodes, is unloaded first and its node deleted as `delete`
would: a constraint left with no target goes, one with another target loses the
target, its weight and the alias. The foster parent stays while it holds
something. The namespace goes when nothing is left in it.

**Making one.** The node takes the namespace or the prefix and `RN`, numbered
from there. A namespace in use gets a number, but with
`-mergeNamespacesOnClash`. With a prefix every node takes it and an
underscore. A missing file gives `RuntimeError` and a reference that stays.

What a plug keeps once its source goes:

| Plug | Keeps |
|---|---|
| a number, a string | the value, but where Maya's node type resets the plug, which then goes back to its default |
| an element of a multi that resets | goes, but in an element of another multi, where it keeps the value |
| a single matrix (`offsetParentMatrix`, `inverseScale`...) | the matrix, stored in the file |
| an element of a multi of matrices | goes |
| the input of a `unitConversion` | the value when the source was loaded, else the node goes |

A constraint loses a target once every connection into `target[n]` is broken,
with its weight attribute, even a locked one. With no target or no weight,
point and pole vector give `restTranslate`, orient and aim `restRotate`,
parent both.

**Names.** A node and a namespace cannot share a name: the one made last takes
the next number after the highest either uses. A namespace that goes frees its
name. `namespace -rename` of the namespace of a reference changes the
reference and its edits, of a nested one it is refused.

`file -query -reference` numbers files from the order the session made them,
so copy numbers change once the scene opens again.

### File paths

Measured in Maya 2022 and 2025 on `deps`.

- `filePathEditor` lists the paths of `file`, `audio`, `imagePlane` and
  reference nodes, and with Arnold those of `aiImage`, `aiStandIn`, `aiVolume`
  and `aiPhotometricLight`, not those of `psdFileTex`, `movie`, `cacheFile`,
  `gpuCache` and Alembic nodes. `-listDirectories` gives each folder once,
  double slashes made one and backslashes made slashes. `-listFiles` takes a
  folder as it is spelled, upper and lower case apart.
- `-replaceString` changes the first place the text is found, and gives
  whether a path held it. The new path has single slashes, but for those that
  start it, and none at the end. A relative one goes under the folder of the
  project.

### Files exported

Measured in Maya 2022 and 2025 on every node of 14 scenes, selected alone.

`file -exportSelected` writes the nodes selected with

- all that is under them and every transform above them, by each path of an
  instanced node,
- what drives a node taken, and what drives that. A transform that drives
  comes with all that is under it, a shape or a joint of a skin with what is
  above it,
- the shading groups of a shape taken, but `initialShadingGroup`, each with its
  `materialInfo` and the light linker. A shading group does not bring its
  members, another set does,
- the deformer of a lattice taken.

`defaultShaderList1`, `defaultTextureList1` and `ikSystem` give the nodes they
list, another default node nothing, and the file then holds no node. A
component gives no node either. The curves drawn on a surface, exported
without it, go under the world.

With `-preserveReferences`, a node of a reference brings its reference node
with every edit, and the light linker when the reference has shading groups.
Without it the nodes are written as the scene's own, their names keeping the
namespace. `file -exportAll` writes the whole scene, its references kept only
with that flag. Maya leaves out a reference that is not loaded with all it
holds, and gives no warning.

`-channels`, `-expressions` and `-constraints` off leave out the animation
curves, the expressions, and the constraints with what only they bring,
`-shader` off the shading groups. `-constructionHistory` off leaves out what
drives a node but its curves, expressions and constraints. A plug whose driver
is left out keeps its value, a shape the points it shows, and the original
shapes stay. A flag that is off stays off for the next exports of the session.
`-exportAll` takes no notice of them.

`-exportSelectedStrict` writes the nodes selected, without what is under or
above them, with the curves, expressions and constraints of each and the
connections between them. A node goes under the world when its parent is not
taken. A set comes empty, a shading group whole.

The file of a selection has none of the scene's own `fileInfo` keys. The one of
the whole scene has them all, and `exportedFrom` with the path of the scene.
The scene, its path and its selection stay as they were, and the command gives
the path as it was given, with no extension added. The cameras and the layer
managers a file lacks are made by Maya when it opens it.

The errors, all `RuntimeError`, in the order Maya checks: nothing selected, no
`-type`, a folder that does not exist, a file that exists without `-force`.

### Files imported

Measured in Maya 2022 and 2025 on `names`, `units`, `layers` and `stage`.

`file -import` takes the nodes of a file for the scene's own, each with a new
UUID. Those of its references keep the UUIDs of their file.

- A name the scene has gets the name of the file and `_` in front, or that of
  `-renamingPrefix`, then a number when that is taken too. A transform renamed
  renames its shape. `-renameAll` renames every node that is in no namespace.
- A node under a parent counts as having a taken name only when a node of no
  parent or outside the DAG has it, which goes for the name with the prefix
  too. In a second group `names_grpA` needs no number.
- A namespace of the file that the scene has gets the next number. It is
  merged only with `-namespace` and `-mergeNamespacesOnClash`. With
  `-defaultNamespace` it gets a number, and names that are taken get one with
  no prefix.
- `-namespace imp` puts the nodes in it, in `imp1` when it is taken. `:` puts
  them in the root, with numbers for the names taken. Without the flag they
  go in the current namespace.
- The cameras, the default nodes and their values, the units, the scene's
  `fileInfo` keys and the name of the scene stay the scene's. Sets,
  partitions, display layers and shading groups join the scene's lists. Render
  layers and their manager are left out of a file that loads no reference, and
  come in with a prefix else.
- References in the file become nodes of the scene. The reference node stays,
  locked, with no file. With `-preserveReferences` they become references of
  the scene. `-loadReferenceDepth none` leaves them unloaded.
- `-groupReference` puts the nodes of the world under a group named
  `-groupName`, `transform1` when that has no legal character. Those of the
  references of the file stay in the world. The pivots of the group are at the
  center of the box of what it holds, as with `group`, and so are those of the
  group `file -reference -groupReference` makes.
- The command answers `None`, the path with `-type`, the path of a reference
  it loaded, or with `-returnNewNodes` the names, those of no path sorted and
  then the paths. Nothing is selected after it.

A file of another type than `-type` raises `RuntimeError` "Error reading
file.", a missing one "File not found.".

A reference node with no file answers empty lists for its edits, and raises
`RuntimeError` "Reference node 'propRN' is not associated with a reference
file." for the rest. Renaming a reference node leaves the name of its
`propRNfosterParent1`. Renamed into a namespace, `new:propRN`, its nodes keep
their names until the file is opened again, when they are in `new` too.

### Members and components of sets

`sets -query` lists the members of a set in an order of Maya's own, which
differs between the `.mb` and the `.ma` of one scene. A member in a
reference that is not loaded is not listed. Components come one per entry
of the component list of the object group, by the transform of the shape
(`block.f[0:2]`, from `blockShape.iog[0].og[0].gcl`).

## Shared traps

- Text encoding: `.mb` text is UTF-8 (`STR ` values, metadata); `.ma` text
  uses the code page of its `//Codeset:` comment. The `externalContentTable`
  CRC is computed on the code page bytes in both.
- `.mb` stores lengths in centimetres and angles in radians, `.ma` in the
  scene's `currentUnit`, so moving a value between the formats needs the
  scene's units.
- `externalContentTable` lists some file dependencies, but only in about 69%
  of production `.mb` and 21% of `.ma`, and never Alembic or Arnold nodes.
- Maya-native path attributes use forward slashes; plugin attributes store
  what they were given (production Yeti `cfn` values use backslashes).
- On open, Maya turns backslashes in reference paths into slashes, in both
  formats, and replaces characters the code page lacks (`Ā` reads `A`).
- A NUL in a string ends it. Maya stops a `.ma` at "Unterminated string",
  and a `.mb` reference path or externalContentTable row with one fails to
  parse. A `.mb` whose reference path is empty crashes Maya 2022 and 2025
  on open.
