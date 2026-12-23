# Whole-map appearance evidence

Run `pugc --json appearance compare REFERENCE.glb NATIVE.pugc --origin-cm X Y Z --meshes MESHES.zip --textures TEXTURES.zip --cameras CAMERAS.json --out NEW_DIRECTORY`. The map must have its matching verified `.pugc.json`. Supply the same cameras, resolution, and alignment for all alternatives. A camera record gives its name, absolute game `eye_cm` and `target_cm`, and positive vertical `ortho_height_cm`; optional clip planes are in cm. Default framing is fitted once to the reference, not independently to the candidate. The controlled capture uses the same reflected screen basis and clip range as the editor camera.

Read the report in this order:

1. **Framing and geometry:** mesh silhouette IoU, projected subject pixels, visible overlap and depth in cm. A nominal mesh silhouette is not an alpha-resolved silhouette. All imported/reference and all saved native object triangles are considered, not just sampled viewpoints of selected props. Hidden/subpixel faces are not visible measurements.
2. **Measurement support:** compare corresponding frontmost projected pixels only when depth and facing normal agree within the reported tolerances and both base colors and visibility are supported. Unknown bindings, unresolved alpha, fractional blends, conflicting coplanar colors and the island/background do not contribute. A clipped view remains partial. Inspect both the pixel count and the fraction of the projected union.
3. **Base color:** compare straight linear-sRGB material factors, decoded images sampled in actual per-corner UV, and vertex color where supplied. Oklab mean, median, p90 and mean vector of the signed difference measure observed color changes, not artistic taste. Error maps color only supported pixels; purple and off-geometry regions are not reassuring zero error.
4. **Pattern:** use RMS and signed gradient alignment across shared 1, 2, 4, 8 and 16-pixel cells. Report each actual game-cm footprint, valid sample count, and dominant gradient-axis difference when directional structure is supported. The within-surface rows additionally exclude batch/material boundaries. There is no texture-orientation estimate when the visible pattern is isotropic or insufficient; a flat match is not proof of texture similarity.
5. **Shading:** the exported controlled directional-shade diagnostic is not scored. Use separate `pugc appearance preview` for actual shaded Three.js browser frames; neither mode certifies PUBG client shading. Do not use independently exposed screenshots, fitted per-arm colors, or arbitrary lighting in place of controlled albedo.

There is no combined whole-map similarity grade. Overlap, photometric differences, texture pattern, and unknown/unseen areas remain separate.

## Reproduce the rotation control with real stock packs

With the wheel and its geometry extra installed, use the shipped `Floating-Planes.pugc` and companion, and both verified native packs:

```bash
python tools/appearance_native_control.py \
  docs/reference-geometry/deliveries/B/Floating-Planes.pugc \
  --meshes /path/to/ugc_meshes_all.zip \
  --textures /path/to/PUGC_Textures_Ready.zip \
  --out /path/to/a/new/control-directory \
  --pugc "$(command -v pugc)"
```

The script selects all 79 placements (four native object IDs) of the unchanged saved map. It generates temporary evaluator-only GLBs with identical position and UV buffers, verifies imported game-space arrays also match between arms, and uses the same fixed cameras in both runs. The negative arm rotates each actual diffuse atlas by 90° without changing any RGBA histogram. Pixel correspondence support and native captures must remain the same. The GLB reference roundtrip canonicalizes a negligible set of near-degenerate faces; the direct in-memory control also uses the exact same full native triangle and UV array objects in both arms.

The temporary GLBs are deleted and must not be redistributed. Only the results, not the raw textures, are necessary for the report. This is a controlled evaluator sensitivity check, **not** an assertion that users can rotate or replace stock PUBG materials.

The [installed-wheel control report](stock-control/control.json) records all four fixed views. Each had identical native frame and support-mask hashes in both arms. The exact reference roundtrip had mean Oklab errors below `3.4e-8`, versus `0.053–0.083` after rotating the decoded stock atlases. The aligned within-surface pixel-gradient cosine fell from above `0.9999999999` to between `−0.108` and `−0.060`. In the direct stock-array positive, the color distance was exactly zero and the two decoded albedo frames were byte-identical. See the [exact overview](stock-control/exact-overview.png) and the [rotated-atlas overview](stock-control/rotated-overview.png).
