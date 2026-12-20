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
- **`connectAttr -nextAvailable`** takes the first free element of its
  destination. On `defaultShaderList1.shaders` it does not: Maya 2025 took
  element 5 with 3 and 4 free, then element 4 in a later file of the same
  session.
- **Plugins.** A plugin a file requires adds its own default nodes when it
  loads (Arnold's `defaultArnoldRenderOptions`, `defaultArnoldFilter`,
  `defaultArnoldDriver` and `defaultArnoldDisplayDriver`), and stays loaded
  for the files opened after it in the session.
- **Hidden nodes.** `ls` with a wildcard finds nodes a plain `ls` leaves out
  (`partitionFilter`, `DefaultAllLightsFilter1`, `selectionListOperator1`...).

### How commands name and order nodes

Measured on Maya 2022 and 2025 (`scripts/mayapy/dump_commands.py`).

- A command names a node by the shortest end of its path that no other node
  shares (`a|b|leaf`), by the whole path when every end is shared (`|cube`
  next to `|grp|cube`). A node under a shape goes by the shape, then by its
  own name when no other node has it (`soloShape->soloCurveShape`), else by
  its whole path under the shape (`a|planeShape->|curve1`).
- `listRelatives` gives bare names unless `-path` or `-fullPath` is set, even
  when several nodes share them.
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
  elements, but a compound not for its children.
- An attribute with one element per instance (`instObjGroups`, `worldMatrix`)
  is written without index in files. The path that names the node tells the
  element, and `connectionInfo` answers with the first path and the index
  (`hero|heroShape.instObjGroups[1]`).
- A missing node raises `ValueError` ("No object matches name") in most
  commands, `RuntimeError` in `nodeType`. `ls` gives an empty list and
  `objExists` false. A name Maya cannot read, with a space or a digit
  first, raises `TypeError` ("Object x is invalid") in most commands, a
  syntax error `RuntimeError` in `ls`, "Invalid object name" in `setAttr`
  and "cannot be found" in `connectAttr`, and `ValueError` ("Invalid path")
  in `delete` and `parent` in Maya 2022, while `objExists` gives false. A
  node found by a name several nodes share comes first once renamed. Of
  the nodes a plug name shares, Maya takes the one that has the
  attribute, `getAttr` gives the value of each when several do, and a
  pattern in `listConnections` stands for each node it matches. A file
  read again lists an instance among the children of its parent where
  the file adds it, right after the node before it.
- A lambert inherits `shadingDependNode` in Maya 2019 and 2022 and
  `paintableShadingDependNode` in Maya 2024 and 2025. `standardSurface`,
  `blendShape` and `polyRetopo` changed parent between versions too.
- `ls` takes plugs and components and gives them back as given, the node
  first by its shortest name, or its path with `-long`. `-objectsOnly`
  gives the node of a plug and the shape of a component, `block.f[0:2]`
  gives `blockShape`, and Maya 2025 gives a node it finds twice once where
  Maya 2022 gives it each time. `-flatten` splits a range of components,
  `block.f[0:2]` into `block.f[0]`, `block.f[1]` and `block.f[2]`.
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
  and `select` with no name changes nothing. A plug or a component stays
  as given. A set stands for its members unless `-noExpand`,
  `-hierarchy` adds what is under a node and `-allDagObjects` gives the
  file's top DAG nodes but the startup cameras. A pattern also finds the
  nodes Maya hides from `ls`.
- `createNode`, `shadingNode` and `parent` select what they make or move,
  `createNode -skipSelect` does not. A deleted node leaves the selection,
  a renamed one stays. Given no node, `delete`, `parent`, `lockNode`,
  `addAttr`, `sets`, `listRelatives`, `listConnections`, `listAttr` and
  `lockNode -query` take the selection, `rename` given one name renames
  the node selected first and `parent` given one node puts it under the
  node selected last. `nodeType` given no node gives `None`.

### What commands answer about attributes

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
- `listAttr -scalar` keeps the attributes of one number, an address
  included, `-hasData` leaves out messages, `-unlocked` locked plugs,
  `-string` takes patterns of the attribute's own long name and
  `-shortNames` gives the short names of the multis and of the attribute.
  `-multi` lists the elements Maya made, which depends on what was asked
  before, and `-settable` keeps outputs Maya computes and leaves out some
  plugs that take values.
- `addAttr -query` answers in centimetres, radians and seconds. A nice name
  the file does not give is `""`, enum names and categories that are not
  set are `None`, a top attribute is its own `-parent`. `-dataType` of a
  number is `TdataNumeric`, of a time `time` and `TdataNumeric`, of a
  compound `TdataCompound`, which a `.mb` gives twice, and of two or three
  numbers the types that take them, its own first. The limits and their
  `-has` flags of what holds no number are `None`. Every flag gives `None`
  for an attribute of the node type.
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
- A locked plug, a plug under a locked one and a connected plug raise
  `RuntimeError` ("The attribute 'x' is locked or connected and cannot be
  modified."). A plug an animation curve drives takes the value. Maya saves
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
  "New name has no legal characters.". The nodes Maya makes in every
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
  connection takes its first free element. Attribute classes tell that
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
  attribute to."), for a type Maya lacks and for a locked node, and
  `ValueError` for a missing node.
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
  its last target. Transforms, shapes, shading groups and render layers
  stay. Deleting a mesh removes the component sets of its faces and their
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
  `-hasMaxValue false` drops the maximum. A default past the
  limits is ignored, a hard limit past the default takes the default along
  and the plug keeps its value. New enum names keep the old limits, and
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
- `sets -name` makes a set of the nodes given, of the selection with none,
  an empty one with `-empty`. A DAG node is a member by its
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
  those of the set. A set is not added to itself. An object that is a
  member by some of its components only is added whole. `-remove` takes
  whole objects out and leaves their components. `-forceElement` takes an object out of the
  other shading groups of its partition, `-addElement` raises "Cannot add
  the following items to the set since they would break the exclusivity
  constraint". Components forced into a shading group get `groupId`
  nodes.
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
- `parent` counts a name given twice once, and one node goes under the
  node selected last.
- `move`, `rotate` and `scale` take the selection when no name follows
  their numbers, an empty list included. Other commands take it for no
  argument only, `delete([])` deletes nothing. With nothing given and
  nothing selected they do nothing and raise nothing.
- `listConnections -skipConversionNodes` lists a conversion node's
  input and output connections as the plugs beyond it, and none of its
  other connections.

### Where transforms are

Measured in Maya 2022 and 2025 on the fixture `transforms`.

- A transform's `matrix` is the scale pivot taken away, the scale, the
  shear, the scale pivot and its translation, the rotate pivot taken away,
  the rotate axis, the rotation in its rotate order, the rotate pivot and
  its translation, then the translation, for points as rows. A joint's is
  its scale, rotate axis, rotation, joint orient, the inverse of its
  `inverseScale` when it compensates its parent's scale, then its
  translation. `xformMatrix` is the same.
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
  it, with no rotate axis, near the node's own angles. The shear stays the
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
- `xform -rotateOrder` keeps the orientation, with `-preserve` or not.
  `xform -worldSpace -translation` and `-rotation` set what the node gets
  in its parent to land there.
- `move` puts the node's translation at a place in the world, `-relative`
  moves it by an offset in the world, one axis with `-moveX`, `-moveY` or
  `-moveZ`. A relative `rotate` turns about the axes of the parent, its
  angles in the node's rotate order. A
  `rotate` or `scale` of a node with no parent sets the values, or adds
  and multiplies with `-relative`.
- `parent` without `-relative` keeps the node's place in the world. Maya
  splits the matrix it needs into translation, rotation, scale and shear.

### What commands answer about references

Measured with references not loaded (`file -loadReferenceDepth "none"`).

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
