# F · Sketch Exchange pavilion

Blind native remake. Author session began **2026-12-22 23:42:42 UTC**; the first complete, verified pair was frozen **23:44:08 UTC** (86 s from recorded start), before receiving any independent evaluation. Work continued on this pair only. Inputs were the four anonymized packet files, public authoring tools and the canonical licensed local stock archives. No target recipe, provenance labels, other author work, or held-out evaluator was consulted. The original target and image assets are deliberately absent from this delivery.

## Native files and replay

- [Native map](Sketch-Exchange.pugc) and [companion](Sketch-Exchange.pugc.json): **20 ordinary static props**; 7 stock IDs, 10 placements left in the brief's 30-prop budget. No uploaded meshes/textures or custom bindings/devices.
- Fixed placement-frame offset [51000, 51000, 1060] cm; no global scale, rotation or reflection.
- [Base](base.json), [recipe](recipe.json), [pair identity](evidence/identity.json), [wheel test](evidence/wheel-evidence.txt), [byte comparison](evidence/replay-confirmed.txt).
- Actual replay used a newly built and installed 1.2.0+appearance.1 wheel, no source checkout on the module path. Both files were byte-identical and the installed CLI verified both geometric clear-volume checks with strict authoring scale. This is not PUBG PC client validation.

```bash
mkdir -p replay
pugc --json compose base.json recipe.json --meshes /path/ugc_meshes_all.zip \
  --expect-pugc-sha256 a08a7f3febdf38b6d8c31e1f20a334fa09adb63f17ce789dacae77a534eb6b2a \
  --out replay/Sketch-Exchange.pugc
cmp Sketch-Exchange.pugc replay/Sketch-Exchange.pugc
cmp Sketch-Exchange.pugc.json replay/Sketch-Exchange.pugc.json
pugc --json verify replay/Sketch-Exchange.pugc evidence/checks.json \
  --meshes /path/ugc_meshes_all.zip --strict-scale \
  --expect-pair-sha256 2cbb47509e2f93bd06a599e38b3b6ac4d420a7a024829eb8f26993138efba540
```

## How the parts were chosen

The raster showed 2 green panels, 4 pale supports, bench pair, separate screen pieces, timber approach, gray base and 4 enamel accents. The anonymous GLB preserved 20 identity-transform geometry groups. The author scanned public native mesh metadata: **741** meshes narrowed to **14** candidates on equal triangle counts. For each candidate the six consistent global corner permutations were tested using least-squares correspondence of stock local corners to measured anonymous target corners. Accepted fits had positive scales, orthogonal proper rotations, and at most **0.000052 cm maximum corner error before rounding**. Other correspondences gave many tens of cm of error and/or distorted, non-orthogonal fits. Direct UV equality failed uniformly: target-minus-stock UVs had an offset of (+2.125, −2.875). This was not treated as a mismatch or copied into the game. Repeating bilinear samples at each arm's own UV on 8,192 area-weighted matching surface samples per placement verified that the actual decoded colors matched despite the different coordinate origin. Where red and blue barrels had identical geometry, the correct stock variant had RGB [0,1] sample MAE below 4e−6, versus about 0.204 for the wrong shade. No visual or numerical selection was made from target object names or texture paths. The [part report](evidence/geometry-material-evidence.json) retains compact measurements and chosen IDs, not source geometry or texture images.

This is a favorable *stock-origin* case: full parts and correspondences were retained in input order. It does not demonstrate finding distorted, reordered, merged, or unrelated foreign models in stock. There is no compensation for terrain, collision semantics, or game shader fidelity. The smallest deliberate compromise is scale rounding to the authoring profile (two decimals) and finite transform serialization. Large canopy stretching is intentional and visible in the standard prop transforms; no guarantee is made that a PUBG client build honors the same authoring limits merely because strict CLI verification passed.

## What the final views show

| Frame | Isolated native | Native with the island | Visual observation |
|---|---|---|---|
| Front | [PNG](views-isolated/front-overview-native.png) | [PNG](views-island/front-overview-native.png) | Green double canopy and open front sit over gray mottled paving; the blue accent inside the pavilion is partially occluded by a pier. |
| Reverse | [PNG](views-isolated/reverse-overview-native.png) | [PNG](views-island/reverse-overview-native.png) | Both wooden slatted public seats show, with an unfilled opening between the thin bamboo screen pieces. |
| Plan | [PNG](views-isolated/whole-plan-native.png) | [PNG](views-island/whole-plan-native.png) | The thin two-panel seam and four light protrusions are present. The warm timber boards and three approach treads run diagonally off the orthogonal paving. |
| Low | [PNG](views-isolated/low-approach-native.png) | [PNG](views-island/low-approach-native.png) | The colored accents read blue/red/red/blue from the outer foot toward the pavilion in the low projection; the front under the roof is clear. Stock ground fills the background and the tips/readability of treads are best seen in the isolated version. |

Without the island, software `appearance compare` returned all four fully framed views with **silhouette IoU 1.0 and measured color support 1.0** each (234,347 front pixel observations). Mean Oklab errors were **1.35e−6, 9.84e−6, 4.36e−7, and 6.24e−5** in the listed view order, not exactly zero. The pixel comparison counted visible geometry only; it did not score unseen surfaces or the island. [Numeric comparison](evidence/comparison-metrics.json) separates depth, base color, anisotropy and pattern. Chromium/WebGL stock preview bound 8/8 material slots and no missing meshes in both environments ([browser evidence](evidence/browser-metrics.json)). There are no source renders in this delivery.

The [11 source/native geometry witnesses](evidence/witness-cli.json) check both canopy panels, gray slab, both landing parts, all three treads and three open-space segments. All passed; largest absolute reported surface-distance delta was **0.00003 cm**. The lowest sampled tread is ~1074.13 cm; actual island terrain under that sample is ~1061.20 cm. The fixed source alignment was left intact rather than seating props separately on the island. These are point/volume and preview checks, not proof of all player collisions or traversal.
