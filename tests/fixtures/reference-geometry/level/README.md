# Level fixture provenance

The original geometry, generated single-color texture data, MAP files and
resulting BSP fixtures in this directory are dedicated to the public domain
under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).
No installed game, maps, textures, or external art assets were used.
Compiler executables, gamepacks, and libraries are not included.

- `quake29-wedge.bsp` (2448 bytes), EricW Tools
  [qbsp v0.18.1](https://github.com/ericwa/ericw-tools/releases/tag/v0.18.1),
  built from `wedge.map` and an original, generated monochrome WAD2:
  `c4b418b063b30b81a47600317121933dcc28689d33dba2a1bcb05589bb9a1393`.
- `ibsp46-wedge.bsp` (4352 bytes), NetRadiant-Custom
  [20260114](https://github.com/Garux/netradiant-custom/releases/tag/20260114)
  q3map2 2.5.17n-git-68ecbed, built from `wedge-q3.map` in an otherwise
  empty baseq3 workspace:
  `e5e5fcf0f99024f2427c8112a556cd379296f7b0d6d22eb2a1c5c7fa718cc29a`.
  A compile-time comment embeds a timestamp, so independent compiles
  need not yield the same bytes.

From this directory, reproduce in a fresh directory with your own
copies of the publishers' open-source compilers:

    python generate.py /tmp/original-wedge-build --qbsp /path/to/qbsp --q3map /path/to/q3map2

The original Valve 220 bracket-axis MAP (`wedge-valve220.map`) and Source
VMF (`wedge.vmf`) use the same wedge. These two extra files are tested
as source documents, not compiled or exercised in a game.

Both independently compiled files import with source bounds
`[-32, 0, 0]`–`[32, 64, 64]`, all 8 expected distinct static vertices,
6 planar surfaces, 12 triangles, and 3 material names. The additional
IBSP patch is present in the compiled file and is explicitly omitted by
the adapter. The Q3 compiler correctly reports a leak: the wedge is
standalone calibration geometry, not a sealed, playable level.

