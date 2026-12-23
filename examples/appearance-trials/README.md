# Whole-site, UV-textured architectural remake challenges

D is Herring Court, a skew outdoor artisan market; E is Tide Loom, an asymmetric two-level waterfront-style exhibit. These are original architectural studies, not native map exports, historical surveys or real sites. Each case is an independent packet: use only the case assigned. Separate brushes/material source identifiers are not controls or native solutions.

The source meshes and color PNGs are CC0. The two coordinate conventions are:

- GLB: right-handed Y-up meters, where source local game (x,y,z) maps to (x,z,-y)/100. Embedded base-color PNGs and per-corner UVs; repeat wrapping.
- OBJ: local right-handed XYZ cm, Z up. The separate MTL and PNGs in textures/ reproduce the same mapping in conventional OBJ UV.
- Both are translated by [51000,51000,1060] cm into game space. cameras.json is the standard game-space pose file with **vertical** orthographic span and declared 690×460. The PNG contact sheet is an independently rasterized cue sheet of the same physical viewing directions/extents and authored textures. The native viewer uses a reflected basis; selected panes may mirror relative to the cue sheet. Do not claim pixel identity between the two renderer paths.

The intended textured scope is the complete new site, not redesigning remote default-island surfaces. Capture the stock-rendered site with and without the default island to retain both texture evidence and site-in-context caveats. No qualifying full PUBG-client validation is implied.

Regenerate the public fixture files from repository root with Python, numpy and Pillow:

    python -B examples/appearance-trials/build_reference.py

The prescribed native authoring surface remains ordinary stock PUGC. The author's brief within each packet is the project request. Do not commit custom imported reference images into a native remake.
