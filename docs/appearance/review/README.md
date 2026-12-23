# Independent blind review: two original full-plot remakes

**D (Herring Court) and E (Tide Loom) are valid native prop-only maps and both final pairs pass the frozen geometry gate. E passes the whole-plot unlit material gate; D does not. Neither passes the local texture-semantics gate.** The starting-island Chromium evidence is visual, not a claim of PUBG PC compatibility, collision, walkability, FPS, lighting fidelity, or equivalence outside the authored plot. A repeatable native build and a successful visual remake are different claims.

## Freeze and measurement

The criteria, origin `[51000, 51000, 1060]` in game cm, cameras, feature groups, source windows and controls were fixed before any author artifact was inspected. [Sealed protocol](sealed/PROTOCOL.md), [manifest](sealed/SEALED.sha256) (SHA-256 `2c9247e932285e47feb512c7cebbd8e7611ba6ea88d3f78eeec057b69ef75b6d`), [exact evaluator](sealed/evaluator.py), and [public packet inventory](sealed/PUBLIC-PACKETS.sha256) are preserved. Hashes are content seals, not public-key signatures. There was no recentering, camera fitting, relabeling, lighting tuning, threshold tuning, or blinded-result feedback to the authors between drafts.

- Each native input is the frozen binary **and** its validated companion, with all three hashes recorded. The independent gate reopens the exact pair, enforces the editor placement profile and case budget, requires only stock static props and unchanged default rule fields, and loads every mesh from the pinned archive. The reported bounds, orthographic silhouettes and depth, and BVH feature witnesses are from actual transformed triangles, never look-alike boxes. Exact native texture and mesh pack hashes are in each report.
- Four fixed 690×460 views per plot are scored without the island, under common unlit production UV/base-color sampling. The geometry layer is nominal mesh depth and is independent of texture alpha. For material color support the two observed front surfaces must have known color, depth difference at most 45 cm, and normal angle at most 28°. Intended reference foreground is the denominator. Native coverage is its own supported fraction of visible front candidates; known cutouts are transparent; unresolved color, sidedness/alpha, blend and conflicting coincident surfaces are not counted as known. Their counts and the missing/extra front pixels are reported explicitly. The frozen material score is CIE Lab D65 / ΔE76, not the public comparator's Oklab.
- The ten fixed source windows use real 3D depth slices: the raster retains a barycentric sample only when its depth is between the sealed planes, preserving the original UV interpolation. Sampled source role and matched known pixels are explicit. The fixed high-pass frequency statistic tests directional strength, anisotropy, angle and pitch independently of color; cross-window ΔE tests whether the intended material contrast survives. No pixels from the island or from unresolved front surfaces can enter color or frequency measurements.
- Optical/site review uses four actual paired WebGL frames with the original island and four without it for each non-diagnostic pair, in Chromium 158.0.8127.0. Match the saved pair, local archive hashes, renderer bundle, light, pose matrix and PNG fingerprints in the manifests. For the finals, all four in-situ views were reviewed; the lossless montages below retain two unmodified information-rich views apiece. Each native final uses 10/10 decoded stock material slots and zero missing meshes. A slot being resolved does not establish complete pixel coverage.
- `terrain.json` gives exact vertex-surface height evidence from the pinned island at the same sealed height-probe coordinates and the native top height above it. Those differences do not establish foundation contact, deck clearance everywhere, or collision. No site alignment change was applied.

## Independent controls

Both original [pre-author controls](sealed/source-controls.json) and a [production-raster replay](production-controls.json) are available. D/E OBJ/GLB triangle positions match within 0.000051 cm, attributed per-corner UVs within 4.34×10⁻⁷, with 6/5 identical decoded source texture images. Identical source passes the whole and local tests; +150 cm and a selectively patched doorway fail true triangle probes. Wrong finishes preserve nominal geometry while failing both whole material gates and all ten local windows. An exact 90° image-pixel permutation preserves the full decoded RGB histogram and nominal geometry but fails the pattern test in all eight directional windows.

The separate [real-stock installed CLI control](../stock-control/control.json) was [independently replayed](stock-control-rerun.json) on the current tree. It held native pair, cameras, mesh/UV and comparison support fixed while replacing two temporary evaluation-only source GLBs' atlas pixels. Four positive views give mean Oklab distance of about 2.6×10⁻⁸ to 3.4×10⁻⁸; with 90° atlas rotation they give 0.0533–0.0831. The direct stock-array control gives exactly 0 versus 0.07115525 with the same 24,899 supported pixels. All 28 checks pass, with the same measured values and rendered-pixel hashes as the installed run; the two source-appearance metadata digests differ across runs. No temporary stock assets are distributed.

## All frozen results

Each row is a different native pair, not a second observation of the same title. Shape columns are four-view means, and the true geometry column additionally requires all feature groups and the bounded envelope. Known is the worst candidate-known view. Color is the mean of the four median ΔE76 values **on paired support only**. The local gate requires all windows and all relations.

| Pair | Placements | Geometry | IoU / depth ≤70 cm | Mean ref. support / min. native known | ΔE76 | Whole material | Local windows / relations |
|---|---:|---|---|---|---:|---|---|
| [D geometry baseline](reports/D-baseline/review.json) | 117/140 | Fail | .9623 / .9862 | .7409 / .8802 | 22.85 | Fail | 1/5, 1/3 |
| [D first complete appearance](reports/D-first/review.json) | 103/140 | Fail | .9352 / .9600 | .8341 / .8825 | 17.85 | Fail | 2/5, 3/3 |
| [D final](reports/D-final/review.json) | 110/140 | Pass | .9779 / .9927 | .8860 / .8808 | 13.97 | Fail | 2/5, 2/3 |
| [E geometry baseline](reports/E-baseline/review.json) | 95/155 | Pass | .9914 / .9978 | .9700 / .9964 | 27.60 | Fail | 0/5, 1/4 |
| [E R1 first saved draft (diagnostic)](reports/E-r1/review.json) | 149/155 | Pass | .9712 / .9844 | .9162 / .9774 | 13.64 | Pass | 2/5, 3/4 |
| [E R2 exploratory draft (diagnostic)](reports/E-r2/review.json) | 152/155 | Pass | .9561 / .9687 | .8675 / .9792 | 19.81 | Pass | 2/5, 3/4 |
| [E R3 first declared complete/final](reports/E-final/review.json) | 155/155 | Pass | .9731 / .9837 | .9107 / .9861 | 13.13 | Pass | 2/5, 3/4 |

All seven passed native validity. R1 and R2 were frozen before feedback but not declared complete; calculated diagnostics are included without duplicate browser captures. R1/R2 passed the arrival and crosswise-branch windows, not the main timber. E final reverses that timber outcome rather than improving both directions together. The D first artifact is never replaced by final data; first D passed both slate windows, then traded those matches for the far better roof coverage and entry finish. Neither final is a complete appearance match. These are two fixed-scope cases, not a causal or general agent/model benchmark; material revisions also changed stock piece geometry.

## Whole-plot optical review

These are untouched stock-textured browser pixels, left original reference and right native, stacked without resizing. [Montage hashes and their input PNG hashes](montages.json) link them to the detailed manifests.

### D: Herring Court

[Open the two in-situ angles](D-final-in-situ.webp) · [all four in-situ original frame fingerprints](reports/D-final/browser-in-situ.json) · [isolated frames](reports/D-final/browser-plot-only.json) · [terrain samples](reports/D-final/terrain.json)

The final reads as one site: a raised diagonal gallery and a visible ramp, two unequal original openings still open, roof now spanning the arcade, and repeated posts seen from the low sight line. The original warm patterned wall reads warmer than the ground in the textured preview, though visibly coarser. The baseline had a gray wall, dirty mottled center court and conspicuous rough stock stripes; the first appearance pair gave better warm-vs-cool separation but its roof read as scattered blue, perforated panels. The final has a substantially continuous directional roof, but clearly blue rather than the source's muted verdigris. At plan scale the floor reads as a few large cement-like slabs with panel seams and fasteners, not fine laid slate; pale entry strips are traced but more mechanically segmented. D retains the pale entry and roof-pattern window passes, but the court orientation mismatch is 74.16° (pitch ×3.87) and turned-wing pitch ×2.203 falls outside the ×2.2 limit. The brick window has 87.08% known and the brick–court median color contrast is ΔE16.15 (<17). Two whole views fail native known coverage (95.48% rear, 88.08% low); the rejected visible samples are coincident-front disagreements rather than absent archive bindings. All 11 true feature groups and the envelope now pass, versus roof high strip 0/3 on both earlier pairs. The main court top is 44.2–45.1 cm above sampled island terrain. The oblique and low views do not show broad burial, but gaps under a ramp edge and stage seams are visible and must not be mistaken for verified footing.

### E: Tide Loom

[Open the two in-situ angles](E-final-in-situ.webp) · [all four in-situ original frame fingerprints](reports/E-final/browser-in-situ.json) · [isolated frames](reports/E-final/browser-plot-only.json) · [terrain samples](reports/E-final/terrain.json)

The stepped E silhouette, all three raised openings, asymmetrical canopy and airy underside are clearly legible. The baseline is accurately shaped but largely gray (dirty paving in place of timber, weak screen separation), while final has a real timber grain, a darker roof and a blue accent. Final terrace and landing read nearly the same beige, unlike the clear reference contrast. In plan the tall deck has large perimeter and interior panel seams; the width-change joint and crosswise branch do not carry the independent reference grain turn. The front and rear also show the screen as a worn blue/gray patchwork rather than even vertical enamel. Roof darkness is good, but its seams look weaker than the reference. All 12 geometry groups pass; the E final clears the independent whole unlit gate. Locally the branch deviates 86.64° with pitch ×.405; blue screen and canopy anisotropy are .0967 and .0868 respectively, both below their frozen floor. Arrival versus main deck ΔE=.43 (<12). Terrain tops at the arrival and low eastern apron stand ~43.2 cm and 48.2–50.5 cm above the original terrain at the fixed witnesses. No broad burial is evident; the elevated deck is meant to have air underneath. Foot contact and any ability to climb the steps remain unverified in the actual client.

## Reproduce

Use the repository root, Python with the `research` and `geometry` extras, and for optional images the `render` extra plus a local Playwright-compatible Chromium binary. Materialize the matching stock packs and island separately. Do not redistribute raw stock textures or substitute a recipe/export for the actual saved pair.

```sh
(cd docs/appearance/review/sealed && sha256sum -c SEALED.sha256)
sha256sum -c docs/appearance/review/sealed/PUBLIC-PACKETS.sha256
python tools/appearance_blind_review.py --out /path/to/fresh-controls controls
python tools/appearance_blind_review.py --out /path/to/fresh-d-final \
  score D final /path/to/Herring-Court.pugc \
  --expected-pair c685fa4978da9fba63e3f7bfb705673616f3d5900d83020187d85c89bdb8fd4d \
  --meshes /path/to/ugc_meshes_all.zip --textures /path/to/PUGC_Textures_Ready.zip \
  --island /path/to/mod_main_level.glb --chromium /path/to/chromium
```

For E final use the matching native binary/companion and `77bf082d028a63d3d973585e309a7927f6320844d662e0d7b97171b0c3e9716d`. Omit both browser flags together to run scores only. The CLI returns success for a completed score even when a map fails a gate; read `gates` and `pass_automated_gates` in `review.json`. The raw JSON preserves per-view, per-window and per-feature witnesses, not just the rounded table. The browser manifests retain all verified original hashes, including uncommitted raw captures; the two lossless montages are the image deliverables here.
