# Choosing a stock finish without adding new game assets

Use the same original reference and normalization options as `appearance inspect`.
The role must be a real measured part. For a single contrasting street wall in
authored case D, for example:

```sh
ASSETS=/path/to/your/local/pugc/assets
pugc --agent appearance rank examples/appearance-trials/D/reference.glb \
  --part r00005 --keep-groups --unit-cm 100 --up Y --query wall \
  --meshes "$ASSETS/ugc_meshes_all.zip" --textures "$ASSETS/PUGC_Textures_Ready.zip"
```

Use `--json` rather than `--agent` to inspect the complete observation, including
candidate slots/texture hashes and reasons proposals were excluded.
An explicit `--ids ID ...` compares a bounded supplied cohort rather than claiming
to search all possible maps. `--project PROJECT.json --copies N` makes each role's
remaining budget a hard gate against that project revision; without a project,
remaining budget is explicitly unknown. `--per-prop-weight N` independently
enforces a stock weight cap. Each role is checked alone; compose and verify the
actual complete map after choosing. Houses remain at native scale and still
require separately checked openings and playable interior routes.

### Evidence and measurement

- The expected full mesh and texture digests are pinned in
  [catalog/pack_contents.json](../../catalog/pack_contents.json). The existing
  `pugc doctor --mode full --offline --cache-dir "$ASSETS"` verifies the local
  archives. A Git LFS pointer is not a ZIP. Use local canonical assets already
  available to the project; no downloads, upstream texture bytes, or source
  material content enter the resulting PUGC.
- Mesh sections map back to native material slots. The supported source is an
  exact editor alias (full path or indexed basename with revision provenance)
  or an explicitly reviewed local binding. A filename guess, unreviewed
  override, unresolved cutout, ambiguous archive revision, or absent texture
  is unknown. Reports include the two pack revisions, editor revision,
  texture entry/digest and per-slot geometric area/usable area.
- Area-stratified samples interpolate actual UV corners; the sampler never
  averages unused texels elsewhere in the atlas. Sampling uses top-left
  image coordinates, sRGB decoded before filtering, and cutout alpha where
  known. A unitless Oklab distribution score uses quantiles from seven
  brightness/chroma/hue projections, not mean RGB; hue and neutral fractions
  are shown separately.
- Pattern contrast uses nearby sample pairs **on the same triangle** at
  1/4/16/64 cm after fitting. Isotropic contrast and game-X/Y/Z contrast are
  separate. X/Y/Z measurements only use faces on which the corresponding
  direction is close to the surface plane. Each lag reports usable pairs
  and abstains below 24; don't extrapolate missing long lags. Polygon
  boundaries, tiny triangles and cutout holes naturally reduce coverage.
  Optional `--facing=+z` (or another signed game axis) selects outward faces
  within 45° of the chosen normal; it is not an occlusion test.
- Lower appearance scores mean closer observed base-color distributions and
  local contrast; this is not a calibrated probability of resemblance.
  A comparable row needs at least 90% supported surface area on each side,
  128 supported visible color samples, and a common measured detail scale.
  Incomplete known coverage incurs an explicit score penalty; fully unknown
  candidates never receive a score or a review recommendation. Color
  alone is not sufficient when detail cannot be compared.
- Search applies native/static, role, per-prop/project budget, and
  geometry review gates first. Only candidates in a bounded geometry
  shortlist and within 0.08 geometry loss of its best reviewable fit
  enter appearance ranking. The fitter uses geometry and role, not
  inferred target material names. Compare `geometry_score` and
  `appearance_score` separately; this does not prove traversal,
  contact, exact stock shaders, roughness/normal maps or client rendering.
  Use signed fixed paired views of the whole saved map for placement,
  lighting, viewpoint occlusion, and artistic judgment.

### Reproduce native calibration

```sh
PUGCTHREEJS_ASSET_DIR="$ASSETS" python -m unittest discover -s tests -p test_appearance_palette.py -v
```

The optional full-pack tests include native **16154/16155**, blue/red cylinders
whose measured size differs by under 2 cm. Their independently bound native
textures produce different observed distributions. The native-on-native
identity control scores zero; this is not an independent external remake.
Native **12093** is a missing-cutout negative control (88.5572% supported
surface area, not a scored match). Pure sampler tests cover unused UV-atlas
texels, unequal material-slot area, transparent cutouts, equal-color-histogram
patterns with different physical scales, and rotated detail direction.

### Compare building pieces when the full target can't fit one prop

Do not weaken the geometry gate to make a large surface into a drop-in fit.
Explicitly compare the stock surfaces you'll consider for a composition:

```sh
pugc --agent appearance finishes examples/appearance-trials/D/reference.glb \
  --part r00001 --keep-groups --unit-cm 100 --up Y --facing=+z \
  --ids 13004 13011 --native-scale 1 1 1 --native-yaw-deg 0 \
  --meshes "$ASSETS/ugc_meshes_all.zip" --textures "$ASSETS/PUGC_Textures_Ready.zip"
```

Both actual stock floors have fully observed upper-face textures. In this
test, 13011's stone paving is closer on physical texture contrast
(0.02050 vs 13004's 0.03427); 13004 is closer on color distribution
(0.04244 vs 0.04561, lower is better). Overall finish scores are
0.06350 vs 0.06739; not a claim of a convincing match. Neither floor
passes the strict single-object fit for this courtyard. Candidate measures
include physical dimensions at the supplied scale, not a proposal to place,
resize, or recolor anything. Compare again at the intended orientation and
scale (native scale remains mandatory for buildings), then compose and
check continuity, joints, contact, openings, and fixed whole-map views.
