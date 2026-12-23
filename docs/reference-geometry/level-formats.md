# Static level geometry inputs

Import levels you own or have permission to use. The result is a local,
measurement-ready reference, not a PUBG map, a decompiler, or a recreation
of gameplay. No game packages, executable level code, or asset downloads
are opened. An unknown BSP version is an error, not a fallback.

| Input | Extracted geometry | Deliberate omissions |
| --- | --- | --- |
| Quake/id-style `.map` | Ordered three-point planes clipped against the other planes of each convex brush; classic shift/rotate/scale or Valve 220 texture axes accepted. Keeps brush/material grouping of worldspawn, func_detail and func_group. | Point entities, interactive brush entities, patchDef2/3 and brushDef/2/3 blocks, UV/texture projection, flags semantics. Tool faces and overlapping brush faces are retained rather than guessed away. |
| Source `.vmf` | Convex solids in the world and func_detail, split by material. Reads repeated side blocks, three-point planes, material names. | Point/interactive entities, hidden blocks, instances, UVs. Displacement faces contribute only their flat brush base and produce a warning. |
| Quake BSP 29 `.bsp` | Model 0 draw faces, reconstructing each polygon from signed surfedges and vertices; miptex names resolved through texinfo. | Submodels, entities, collision hulls, lightmaps and texture data. |
| Quake III IBSP 46 `.bsp` | Model 0 planar and triangle-soup draw surfaces, local draw indices, shader labels. | Patches, flares and other surface types (reported), submodels, entities, collision, shader semantics, lightmaps and texture data. |

Explicitly unsupported: GoldSrc BSP 30, Quake II IBSP 38, Source VBSP,
BSP2, other IBSP versions, compressed/proprietary BSP variants, idTech 4
Version-prefixed .map. Keep the original file. For unsupported uses,
provide a rights-cleared static mesh exported by the owning editor.

All of these adapters retain the source coordinate values and report Z up.
They do **not** infer a physical scale from a file extension. Use one
known dimension, and pass centimeters per source unit explicitly:

    pugc --json reference import level.bsp --unit-cm 2.5 --out level.ref.json
    pugc --json reference show level.ref.json

Here 2.5 is illustrative, not a canonical game-to-centimeter conversion.
Supply source origin, rotation, or reflection only when needed to align
with your workspace. Material names are labels, not photometric evidence
or PUBG material IDs. Surfaces may include sky or tool materials; inspect
before choosing geometry to rebuild.

The parser uses only Python's standard library. It accepts UTF-8 with an
optional BOM and warns on a fallback to Windows-1252. Malformed or open
brush solids, duplicated/redundant planes, nonfinite coordinates,
out-of-range BSP indexes, malformed lump ranges, and limits exceeded are
reported rather than clamped. Input is limited to 32 MiB for text MAP/VMF
or 160 MiB for BSP, 96 sides per brush, and 100,000 output parts or
1,000,000 output triangles. It does not read point entities or solve
editor instances, and it is not a byte-for-byte map round trip.

## Primary references

- [id Software's Quake MAP reader](https://github.com/id-Software/Quake-Tools/blob/master/qutils/QBSP/MAP.C) and [BSP29 layout](https://github.com/id-Software/Quake/blob/master/WinQuake/bspfile.h).
- [EricW Tools qbsp options and Valve MAP support](https://ericw-tools.readthedocs.io/en/latest/qbsp.html).
- [Valve Source SDK BSP compiler, VMF planes and brush loading](https://github.com/ValveSoftware/source-sdk-2013/blob/master/src/utils/vbsp/map.cpp).
- [id Software's Quake III BSP46 layout](https://github.com/id-Software/Quake-III-Arena/blob/master/common/qfiles.h) and [renderer surface loading](https://github.com/id-Software/Quake-III-Arena/blob/master/code/renderer/tr_bsp.c).

## Compiler-produced tests

The [fixture directory](../../tests/fixtures/reference-geometry/level)
includes original CC0 wedge sources, two actual compiler outputs, and
the generator. Both BSPs retain all eight wedge corners, the six planar
faces and the twelve expected triangles, with three material groups.
The IBSP source also contains one unrelated curved patch; the compiler
emits it and the reader reports its omission. These fixtures verify
static geometry; they intentionally are not sealed, playable game maps.

The source VMF/Valve 220 tests use standalone generated brush blocks
and check a sloped face reconstructed from three-point planes. A Hammer
compile or any PUBG client is outside this verification.

    python -m unittest discover -s tests -p test_reflevel.py

