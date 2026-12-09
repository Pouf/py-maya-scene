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
  (`mayaBinary`, `mayaAscii`). The flag byte is 1 for a namespace (`-ns`) and
  2 for a reference made without one (`-dns -rpr`), whose renaming prefix
  then takes the place of the namespace.
- `FREF` (`file -r`): one per top-level reference, the same layout without the
  depth. Its deferred flag is always 1, like the `-dr 1` of every `file -r`
  line; only `FRDI` tells deferred references apart.
- Paths are stored unresolved: environment variables kept, and no `{n}` copy
  number for a file referenced twice (Maya adds it on load).
- The `-op` string caches the referenced file's own header, its `INCL`
  references included. Deferred references have none.
- The trailer `INCL` lists the top-level reference paths, in `FREF` order.
- The reference node (`REFN` group) holds a `REFE` chunk (its `ed`
  attribute): the reference edits, see below.

### Reference edits (`REFE`)

The value (after `ed\0` and the flag byte) is the owning reference node name,
then two sections with the same layout: a u32 group count, and per group a
reference node name, a u32 edit count and the edits. Fixtures always leave the
first section's groups empty; production files sometimes put parent edits
there. Each edit is a u32 kind and NUL-terminated strings, as in the
`dataReferenceEdits` lines of `.ma` files:

| Kind | `.ma` command | Strings |
|---|---|---|
| 0 | `parent` | node, new parent, flags (`-s -r `) |
| 1 | `addAttr` | node, long name, short name, arguments |
| 2 | `setAttr` | node, attribute, MEL arguments (` -type "string" "P:/a.exr"`) |
| 3 | `disconnectAttr` | source plug, destination plug, flags (`-na`) |
| 4 | `deleteAttr` | node, attribute, flags |
| 5 | `connectAttr` | u32 side, then: side 3 or 4 (the referenced plug is the source or the destination): reference node, plug, placeholder, extra; side 0 (both ends referenced): reference node, source, destination, two placeholders, extra |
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
node. Locking a node is not an edit. All 786 production `.mb` files decode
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
when the shape has `pt` tweaks (Maya loads either name the same). `.ma`
writes it as the `vt`, `ed`, `n`, `fc` (with the faces' `mu` and `mc`
lists), `cd`, `cvd`, `pd` and `hfd` statements. In order:

| Part | Layout |
|---|---|
| Points | u32 float count, then x, y, z 32-bit floats per vertex, in centimetres |
| Edges | u32 word count, then 2 vertex indices per edge. Bit 31 of the first one is set on hard edges, whose third `.ma` value is 0 |
| Faces | u32 word count, then a word per face edge. The low 29 bits are the edge index, bit 31 marks an edge used in reverse, written `-1 - index` in `.ma`, bit 30 ends a loop and bit 29 ends a face. A face's last edge has both, the last edge of a loop that a hole follows has bit 30 only |
| Normals | u32 float count, then x, y, z per face vertex up to the last one set, 1e20 for the others (`n`). If there are any, a u32 flag, 0 when Maya saves a mesh it built and 1 once it has read the normals from a `.ma` mesh value. Its meaning is not known |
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
The nice name, the enum names of an `aENM` such as `world:local:far=5`, the
parent name, a u32 (0 so far), the minimum and maximum, the soft minimum and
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
- Default nodes keep the root namespace prefix (`:initialShadingGroup`).
- `cmds.rename` on a transform also renames its direct shape children whose
  name starts with the old name, by replacing that prefix (`boxShape`,
  `boxShape1`, `boxShapeOrig`, even `boxer`), namespace included
  (`ns:boxShape` > `otherShape`). It leaves `myboxShape`, child transforms
  and deeper nodes alone. Renaming a shape renames nothing else.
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
  reference made without a namespace has `-dns -rpr "prefix"` for `-ns`. `-typ`
  must match the file: a `.ma` path with `-typ "mayaBinary"` loads nothing,
  silently (the reference still reports loaded). The same holds for the file
  type string of `.mb` `FRDI`/`FREF`.
- `dataReferenceEdits`: the owner, then every group of both sections in one
  list (`"node" count` and the edits), with no section counts. The first
  section ends with the owner's own group (all fixtures and production
  files). Edit arguments are MEL inside a MEL string, so escaped twice. Maya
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
