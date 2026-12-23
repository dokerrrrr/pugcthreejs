# D: Herring Court

Use [Herring-Court.pugc](Herring-Court.pugc) with its [matching receipt](Herring-Court.pugc.json). This is the final pre-evaluation candidate: **110 stock Props**, 6 object IDs, 0 devices, scale 0.10–2.76, below the 140-Prop limit. Default island and rules were not edited. It contains no new models, textures, material overrides or reference art. Final pair SHA-256: `c685fa4978da9fba63e3f7bfb705673616f3d5900d83020187d85c89bdb8fd4d`. File digests are in [FREEZE.sha256](FREEZE.sha256).

## What was actually built and seen

The pair preserves the site in the packet's fixed game frame: the masonry screen has unequal openings, the perpendicular return is separate and open, the pale entry and loading accents flank the broad paved court, and a rising diagonal connector links a raised gallery with a six-post, cross-sloped canopy. Two low fittings and a smaller dark visor remain. I inspected these saved paired screenshots (reference left, native right):

- Whole isolated plot: [courtyard](evidence/whole/courtyard-overview-pair.png), [rear](evidence/whole/rear-overview-pair.png), [plan](evidence/whole/whole-plan-pair.png), [through bays](evidence/whole/through-bays-pair.png).
- Same island mesh and exposure on both sides: [courtyard](evidence/island/courtyard-overview-pair.png), [rear](evidence/island/rear-overview-pair.png).
- Closer author-only cameras, not whole-plot coverage: [both screen doors](evidence/close/screen-two-doors-pair.png), [return](evidence/close/open-return-pair.png), [connector and arcade](evidence/close/gallery-connector-pair.png).

Material and construction decisions:

1. The frozen [geometry-first baseline](baseline.pugc) (117 Props) reproduced the assemblage cleanly enough to navigate the layout, but its broad paving was broken gray tiles, the two approaches looked like stretched stone, the wall was gray instead of brick and the two roofs read as the same mottled panels. See its [courtyard](evidence/history/baseline-courtyard-overview.png) and [plan](evidence/history/baseline-whole-plan.png).
2. The frozen [first appearance pass](appearance.pugc) (103 Props) restored brick, a separate quiet dark visor, and used yawed repeating surfaces. The candidate list and diffuse-atlas name made 12066 look promising. The public `appearance preview` [plan](evidence/history/appearance-whole-plan.png) disproved it: the blue stock mesh is damaged and left most of the canopy open. It also showed 13004's visible face is mostly olive concrete, even though a tile atlas is bound to the asset. An atlas hit, a good nominal fit, and a complete binding table were not enough.
3. `asset` and direct inspection of the pinned stock triangles identified 12065 as the intact version with a nearly continuous corrugated sheet section. I aligned that section (not the bounding box of fence plus posts), pointed the inherited brackets inward, and backed the fitted pieces with a thin dark solid fascia. One intermediate browser render still showed gray confetti and strips: the fascia intersected wave troughs. Lowering just the fascia face and keeping its lower lip fixed let the blue sheet read continuously without changing the building's pitch. In the final close view the corrugation is clear, but the sheet is **blue, not verdigris**, ribs are visibly coarser than the reference, and there is noisy overlap at the stepped far end and a fine seam between the rows. The fascia is not a second tall roof.
4. The final yard and gallery use the same 13003 laid rectangular stock plates, with the assembly rotated to follow the gallery. Smaller repeats communicate courses better than the viewed intermediate large-slabs version, but these are warmer industrial plates with fasteners and much coarser spacing than the source's cool fine slate. Pale plaster decks set off the entry and loading strip more clearly; their integral borders and stepped silhouettes remain visible and are not sandstone. Brick 12059 provides actual warm masonry, but the stock baked wear, repeated cap and stretched lintel face are obvious in close views. The 16200 visor preserves a small dark plane with only subdued directional banding, not the original standing-seam texture.

## Geometry and limits

Public CLI [verification](reports/Herring-Court.verify.json) passed four complete native triangle clear-volume checks: both screen apertures, the return and central arcade. Separate [native triangle probes](geometry-check.json) measured widths of **187, 222, 135 cm** for source widths 191, 226, 137 cm, respectively; 781 central aperture rays were unobstructed. Approximate height above the court is 209 cm at both doors and 174 cm at the return. The adjacent shelf still occupies some of the approach to the narrower opening; these are aperture measurements, not a claim that every route through the small door is unobstructed at player width and height.

The connector's three widthwise test tracks each had 47 support points from foot to upper landing, with no missed top surface and ~85.8 cm rise. It is steep and has a visible edge/lip. The sampled roof interior (16 cm inset / 12 cm grid) had support in **2,208 / 2,208** probes, **2,207** intersecting the metal skin. The pitch follows the reference's 5.99° crossfall; skin troughs and a small amount of exposed backing account for top heights 1.1–12.8 cm below the ideal plane at the samples. All six supports meet or slightly embed into the deck and fascia at their centers. These tests are neither continuous clearance proofs nor tests of the PUBG collision proxies.

The fixed source floor is elevated: the pinned island-probe [courtyard terrain](reports/terrain-court.json) is 1062.53–1064.84 cm under a floor top of 1109 cm, and [gallery terrain](reports/terrain-gallery.json) 1056.43–1063.51 cm under 1195 cm. All those sampled island points stayed below surface. Island frames show exposed/suspended edges rather than a flush join, in particular below the gallery. No island changes or extra unrequested supports were used to hide that. Import, shader rendering, movement, asset collisions and gameplay **were not tested in PUBG PC**.

## Frame coverage

Actual shaded frames were generated by Chromium 158.0.8127.0 / Three.js using `material-check` at 690×460 per arm (1380×460 pair), shared stock base-color bindings and lights, orthographic cameras and 10–8500 cm clip. Capture manifests for [whole](evidence/whole/browser.json), [island](evidence/island/browser.json) and [close](evidence/close/browser.json) include each absolute camera setting and image hash. Whole-view cameras are the public packet exactly; the two island poses reuse its first two cameras; [close poses](close-cameras.json) are authored separately. Mesh import was complete in all nine frames. All 10 used native material slots resolve to stock base color, one cutout resolved, and all 300 reference triangles are textured in the capture manifests. This is availability per captured scene, not a count of visible pixels for each material or a claim about in-client shaders; shared island details are not included in that slot count.

This is the **separate, unlit** public comparison of the four isolated whole views. See the [detailed report](evidence/unlit/report.json) and [albedo pairing](evidence/unlit/whole-plan-paired-albedo.png). All 28,984 native triangles entered the four fully framed captures; visibility is only frontmost under that camera. The purple bands around some brick lintel overlaps mark conflicting coincident surfaces, not missing asset bindings. They were not counted as valid albedo matches.

| Camera | Native visible triangles (one-sample) | Native base-color support / native front pixels | Matched reference/native pixels | Mesh silhouette IoU | Mean Oklab distance (matched only) |
|---|---:|---:|---:|---:|---:|
| Courtyard | 3,920 | 80,534 / 82,749 | 77,188 | 0.982 | 0.0671 |
| Rear | 3,503 | 65,032 / 68,114 | 61,883 | 0.979 | 0.0702 |
| Plan | 4,120 | 132,160 / 132,204 | 127,233 | 0.983 | 0.0665 |
| Through bays | 1,232 | 29,179 / 33,129 | 26,828 | 0.967 | 0.0809 |

## Replay

The replay script records the exact CLI commands. Given this repo installed with its geometry dependencies, the public D packet and directory containing the three pinned stock packs (listed and hash-checked in the script), run:

```bash
PYTHONPATH="$PWD" PYTHON_BIN=python bash docs/appearance/deliveries/D/replay.sh \
  examples/appearance-trials/D /path/to/stock-packs /path/to/new-output
# Pass /path/to/chromium as the fourth argument to reproduce image captures.
```

The replay run used Python 3.12.16, NumPy 2.3.5, SciPy 1.17.0, Shapely 2.2.0, and toolkit checkout `11e432adccae0a2913109799c9b6c512f7d8672e`. Public `asset` + the three author scripts + public `compose` reproduced all three exact recipes, binaries and receipts, byte for byte, from an empty output directory, then verified the final pair and reproduced the sampled geometry report. Raw packs, swatch atlases, browser binaries, exported stock meshes and intermediate working files are not included. The included stock-view screenshots are the evidence, not raw game assets and not part of the CC0 source fixture.

What was missing in the author workflow: a geometry-aware way to see the **front winning material and traversable surface** for an asset in a chosen orientation before assembly. Stock binding/fit ranks did not expose 12066's already broken roof section or 13004's distinct top/edge atlas roles. The author had to inspect an actual pair of browser views and then get role-projected triangle witnesses outside the CLI for the roof scale/skin and the short inclined ramp. Browser frames include slot availability but not per-frame visible pixel support; for that I needed the separate unlit pass. This should not be replaced by a single similarity number.
