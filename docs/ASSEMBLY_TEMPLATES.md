# Reuse a static assembly from an existing map

Use an explicit confirmed selection, supply the world frame, and publish a
copy with the standard native `place_assembly` operation. There is no
second representation of map geometry.

```sh
pugc --agent import empty.pugc gate.json
pugc --agent inspect gate.json --assembly Gate --save-assembly bay.json \
  --name bay --origin-cm 50350 51000 1200 --yaw-deg 0
pugc --agent compose gate.json copy.json --include-assembly bay.json \
  --meshes parts.zip --save-candidate work/north
pugc --agent publish work/north --out north.pugc
pugc --agent verify north.pugc work/north/checks.json --meshes parts.zip
```

Use the project SHA from `inspect` in `copy.json`. The operation is
`{"op":"place_assembly","id":"north","assembly":"bay","at_cm":[52000,52000,1200],"yaw_deg":90}`.
Supply normal recipe checks; for the example gate, a `gap` along `+Y`
between `north/gate-a` and `north/gate-b` is 600 cm. A standalone
`verify` request needs a nonempty check list, and the candidate creates
`checks.json` only when one was supplied.

## Selection, coordinates, and protection

- Inspect can export a whole assembly or other explicit selection using
  common filters, or read a confirmed `--selection-file` from the revision-bound
  selector. The file's revision, IDs and pose fingerprint are rechecked
  against the current project. Output contains the full selected set in
  original project order, independent of page size or the evidence order.
- Extracting a device, unsupported model, opaque placement or approved road
  rejects the entire export. The template carries local `at_cm`, complete
  XYZW orientation, nonuniform scale, static model/zone and role. It never
  carries an original map's opaque records, `game_original`, approvals,
  paths to input files, devices, settings or events. Original records on
  the receiving base remain unchanged; each copy is an ordinary new
  game record.
- The frame's point and yaw define its local +X in game XYZ cm, Z up.
  Extraction applies (R_z(-yaw)(p-origin)) to positions and left-multiplies
  orientations by the inverse yaw. Placement applies the inverse
  transform in the new frame. Own tilt and scale are preserved without
  rounding. Geometry-independent size is based on pivot extents; explicit
  meshes permit local mesh AABBs. A mesh-based selection cannot silently
  proceed with incomplete mesh coverage. Only displayed sizes are rounded.
- A simple source ID becomes the same local ID. The escape is reversible:
  percent becomes `%25`, then slash becomes `%2F`. For example
  `old/post%2F` becomes `old%2Fpost%252F` within the assembly. The template
  names both ends of the mapping; output IDs add one copy prefix.

The portable `pugc-assembly/1` envelope contains exactly one native
`assemblies` definition, the exact frame and its hash, the definition
hash and source/selection hashes, plus original-to-local IDs and confirmed
record indices where available. A confirmed selection can come from an
import without a receipt; synthesized IDs are still addressed explicitly.

`--include-assembly` is repeatable for disjoint names. Collisions with an
existing definition are errors, not overrides. Inclusion validates the
definition and its current model/profile allowlist, then applies the
ordinary native budgets and expansion limit. A candidate keeps the resolved
definition in its recipe and the source history in its manifest; neither
the portable template file nor the original map is needed for repeat
verification or revise. Manifest identity includes the inherited definition
source history as well as the exact current recipe.

## Edit all copies or just one

A named recipe patch replaces one existing native field in a definition:
```json
{"schema":1,"replace":[{"assembly":"bay","part":"gate-a","field":"at_cm","expect":[-350.0,0.0,0.0],"value":[-350,0,100]}]}
```

```sh
pugc --agent revise work/north taller.json --dry-run
pugc --agent revise work/north taller.json --save-candidate work/taller
```

The preview compares decoded game records and reports affected copies,
deleted/excluded instances, and explicit local overrides of the same
field. A missing local part is reported at its patch address. A local
override is a conflict unless that named edit explicitly uses
`"allow_shadowed":true`. Then local values still win where present;
`only` can additionally guard the actual permitted affected IDs. To move
one copy's part, append a normal `update` for `north/gate-a` without
changing the definition.

## Measured cost

Offline-installed native CLI, common setup excluded. Both sizes were
confirmed against decoded poses, metadata, and an independently verified
position check. This is a structured transcription benchmark, not a
model trial. The manual path uses the compact `--agent inspect` page and
native inline assembly data, rather than repeatedly printing verbose
unfiltered project JSON.

| Parts | Manual native compose input / total stdout | Prepared Python compose input / total stdout | Saved definition compose input / total stdout | Extraction stdout |
| --- | ---: | ---: | ---: | ---: |
| 2 | 256 / 774 | 276 / 463 | 123 / 748 | 267 |
| 100 | 6,864 / 5,433 | 7,864 / 465 | 123 / 746 | 263 |

Visible counts use public `o200k_base`. A prepared Python adapter was
170 source tokens if it had to be written; with a ready adapter, the
expanded recipe IO is not model-authored text. Its map and receipt were
byte-identical to the saved definition. Manually transcribed decoded
results matched including metadata and quaternion sign equivalence, but
integer/float representation differences can change binary and receipt
hashes. The saved 1,804/55,981-byte definitions were not retransmitted in
the authored request. This makes a new copy one operation regardless of
size, not a claim that a ready Python adapter is slower or less capable.

```sh
python -m unittest discover -s tests -p test_assembly_extract.py -v
python tests/benchmark_assembly_extract.py --pugc /path/to/installed/pugc
```
