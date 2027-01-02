# CLI requests and responses

Put `--json` before the command. Standard output contains one JSON
document with schema 1. The process exit status matches `exit_code`.

| Code | Result |
| --- | --- |
| 0 | Operation completed |
| 1 | Invalid map, project, or request |
| 2 | Discrepancy detected |
| 4 | Resource unavailable or coverage incomplete |
| 5 | Write failure, revision conflict, or candidate hash mismatch |
| 64 | Invalid CLI arguments |

## Compose a layout

`pugc --json compose BASE.json RECIPE.json` encodes a map and checks its
decoded game records and receipt in memory. Add `--out MAP.pugc` to run
the checks on the staged files and publish the pair. The base project is
an input. A repeat run starts from the same base snapshot. To continue
editing the built state directly, import the published map and receipt.

Use `data.project_sha256` from `init`, `import` or `inspect` as
`base_sha256`. The request accepts `schema: 1`, `base_sha256`,
`operations`, optional `checks`, and optional local `assemblies`. Each operation can refer to earlier
placements in the same request. The operations follow the batch edit
contract below. Checks follow the standalone verification contract.
Use `-` as the request path for `compose`, `edit` or `verify` to read one
JSON document from standard input.

The response reports the candidate's `pugc_sha256`, total instances,
net counts of added, updated and deleted IDs, and individual check
results. `data.publication` is `preview` for an in-memory result,
`published` after successful output, or `rejected` when verification of
the encoded candidate fails. Exit 2 reports an unmet condition, 4 reports
missing coverage. Each candidate hash identifies the bytes that were
checked, including on rejection.

Publish with `--out MAP.pugc --expect-pugc-sha256 HASH` to require the
binary from a successful preview. Use its `data.pugc_sha256` as `HASH`.
A mismatch returns code 5 and `candidate_changed` before the staged files
are installed. The diagnostic includes `expected_sha256` and
`current_sha256`. Preview the current recipe again to get a fresh hash.

`revision_conflict` also returns code 5 with `expected_sha256` and
`current_sha256` in the diagnostic. Run `pugc --json inspect PROJECT --id ID`
on the current project for each affected instance, update the operation
using its current fields, and refresh the recipe's `base_sha256` with
`data.project_sha256`. Preview again before publishing.

`pugc schema TOPIC` prints a standalone JSON Schema for `compose`, `edit`,
`verify`, `project`, `receipt`, `response` or `source-ref`. The request schemas
describe native game-space projects. With `--json`, the schema is in
`data`. The wheel includes the contracts. [Runnable layout example](../README.md#make-a-layout-from-one-request)

### Repair a recipe in one pass

`pugc --agent compose BASE.json RECIPE.json` and
`pugc --agent edit BASE.json EDITS.json --dry-run` gather independent
authoring errors before opening geometry or creating a candidate. There
is no extra validation command on success. `--json` and human output keep
their existing behavior.

Diagnostics carry an RFC 6901 `pointer` to the authored JSON field.
`path` is still the request filename (null for stdin); syntax errors include
one-based `line` and `column`. For example, an unknown field at
`/operations/1/fields/yaw_deq` suggests `yaw_deg` with `unit: "deg"`.
Suggestions never change the input. A `dependent` diagnostic carries
`depends_on`, the source pointer to repair first. Bad structure exits 1;
a stale, correctly formed `base_sha256` exits 5 before any dependent work.

Agent requests are limited to 4 MiB UTF-8 and 64 nested levels. Duplicate
JSON keys are rejected; the agent checks up to 10,000 authoring operations,
assembly parts and checks per collection. Arrays and assembly copies
share the existing 10,000-placement expansion cap, checked before expansion.
Keep the full list with `pugc --agent --full-report diagnostic.json compose BASE.json RECIPE.json`,
then page it with `pugc --agent report diagnostic.json --field diagnostics --offset 3`.
The report is written only if requested, including on a structure error.

## Assemble from parts

`search` accepts a purpose, dimensions in meters, a tolerance, a maximum
instance weight, and a result limit. `inspect` accepts `--id`, `--assembly`,
`--zone`, and `--bounds XMIN YMIN ZMIN XMAX YMAX ZMAX` in centimeters.
With `--meshes`, the selection uses native geometry bounds.
`--terrain` also returns ground elevations at the selected pivots.

`inspect --list` returns a page in saved order, including each placement's
ID, assembly, role and source when present. Use `next_offset` as the next
`--offset` until it is null. The default page contains up to 20 placements.

Use `pugc --json search --shape 3 .56 .56 --tolerance .2` to fit a
part's game-axis dimensions in meters across all static prop categories.
The example can find an upright pillar and suggest laying it sideways
as a beam. The search tests right-angle orientations at native scale.
Enterable buildings stay upright. The tolerance applies to each axis.

Each result's `fit` gives the oriented `dimensions_m`, the maximum size
error `max_error_m`, and a game-space `rotation_xyzw` for a batch edit.
Add `--scale-range MIN MAX` to allow each local scale component to vary.
For example, `--shape 3.3 .60 .45 --scale-range .75 1.5 --tolerance .02`
fits a slightly longer, thinner beam. The factors follow the profile's
minimum and decimal precision. Enterable buildings use native scale.
Within the tolerance, the search prefers less unequal stretching and
then less resizing. Without a tolerance it prioritizes size accuracy.
Copy `fit.scale` and `fit.rotation_xyzw` into the batch edit fields.

The initial search uses catalog samples. With `--meshes`, it searches
the props present in that ZIP using their complete mesh bounds and adds
`fit.bounds_cm` as lower and upper XYZ corners after scaling and
rotation, relative to the pivot. Subtract the lower corner from the
desired minimum corner to get `at_cm`. Confirm joins and visible
surfaces using the complete meshes.

Measured bounds are cached by archive SHA-256 under
`$XDG_CACHE_HOME/pugcthreejs/mesh-bounds` or
`~/.cache/pugcthreejs/mesh-bounds`. Repeat searches reuse these
measurements and a changed archive is measured separately.

<a id="signed-gap"></a>
**Signed gaps.** Sink one prop into another to expose just the part you need.
In an ordinary project with a wall already placed, this operation and check
request a 20 cm inset along game +X.

```json
{"op":"place_relative","id":"trim","anchor_id":"wall","objectId":12005,"assembly":"Facade","axis":"+X","gap_cm":-20}
```

```json
{"id":"trim-inset","type":"gap","anchor":"wall","other":"trim","axis":"+X","expected_cm":-20,"tolerance_cm":0.1}
```

Use `measure-gap map.pugc wall trim --axis +X --expected-cm -20` on the saved pair.
Positive values separate the planes, zero aligns them, and negative values move
the near plane inward. For a floor or rotated wall use `attach` with opposing
face normals and a signed `gap_cm`, then a `joint` check with `expected_gap_cm`.
A signed distance measures planes only. A large inset can pass through the back.
Review player views and use independent `clear_volume` or `walkable_route` checks
for space the design requires. Deliberate visible or route changes are valid.
Keep the expected effect in the design notes. For manual 3D projects use
explicit positions or parallel front placements in the [creator card](../creator/START.ru.md).

Use the current project SHA-256 in the request. `seat` sets the Z
coordinate of an existing support. `place_relative` adds an instance
along a signed game axis. A plane at the outermost vertex of each
support determines the distance along that axis. The report also shows
overlap on the cross axis and contact with the support surface. Terrain
elevation comes from the triangles under the mesh's lowest points.

```json
{
  "schema": 1,
  "base_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "operations": [
    {"op": "seat", "id": "gate-a", "support": "terrain"},
    {"op": "place_relative", "id": "gate-b", "objectId": 12005,
     "anchor_id": "gate-a", "axis": "+X", "gap_cm": 600,
     "support": "terrain", "assembly": "Gate"}
  ]
}
```

`add` and `update` accept `at_cm`, `rotation_xyzw` or `yaw_deg`,
`scale`, and metadata inside `fields`.

```json
{"op":"add","id":"gate-a","fields":{"objectId":12005,"at_cm":[50000,51000,1064],"yaw_deg":0,"assembly":"Gate"}}
```

A nonempty string sets `role` or `source`, and
`null` removes the field. `delete` takes an ID. `edit --dry-run` returns
`changes` and `result_sha256`. Applying the batch checks the revision
under a lock. Use `scale: [1, 1, 1]` for buildings that players can enter.
`search` and `asset` flag these models with `prefer_native_scale`.
At other scales, `place`, `edit`, `validate`, and `build` return a
`house_scale` warning. A successful operation still has status `ok`.
The Toolkit identifies buildings by model category and name. A house
without a recognized access classification gives a `house_scale_unknown`
warning on scaling. Override the classification with `enterable: true`
or `enterable: false` in the profile.

Use `array` in a game-space edit or compose request for a line, grid or
three-dimensional arrangement. It takes the same `fields` as `add`.
The first pivot is `fields.at_cm`. Each axis adds an integer multiple of
its `step_cm` vector in game coordinates. The last axis changes fastest.
Generated IDs append each zero-based index to the prefix with a hyphen,
so the first ID below is `rail-0-0` and the last is `rail-1-9`.
Each generated placement uses the supplied orientation and scale.
With optional `support` set to `terrain` or `water`, the geometry
engine sets each pivot's Z from the model's lowest vertices at that XY.
When a compose recipe seats a placement through `seat`, a supported
`array` or `place_relative`, the response includes
`support_observations`: sampled minimum and maximum surface heights at
the model's lowest-vertex XY samples, their difference
(`sampled_relief_cm`), sample count and operation label. Because the
placement is seated against the **highest** of the sampled points, a
large relief means the lower samples have an equally large gap to that
low-vertex plane, despite successful compilation. A single sample
cannot demonstrate a flat footprint. Use the compact `--agent`
summary to find the largest sampled relief; `--json` or
`--full-report PATH` retains every observation. If a later operation
moves, changes or deletes the instance, the observation is marked
`changed_geometry` or `deleted` instead of `same_geometry`. These
measurements are operation-time samples, not an independent final
binary verification, exhaustive support/contact test, or an in-client
collision claim. No automatic relief tolerance is enforced.

A request can expand up to 10,000 placements across its arrays. Normal
profile budgets apply to the finished map. Duplicate IDs report the
conflicting placement and stop the batch.

```json
{"op":"array","id":"rail","fields":{"objectId":12005,"assembly":"Aisle","at_cm":[50000,51000,1200]},
 "axes":[{"count":2,"step_cm":[0,600,0]},{"count":10,"step_cm":[200,0,0]}]}
```

### Place a local assembly

In `compose`, declare a reusable list of parts in `assemblies` and refer
to its name in each `place_assembly` operation.

```json
{
  "schema": 1,
  "base_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "assemblies": {
    "frame": [
      {"id": "left", "fields": {"objectId": 12005, "at_cm": [-350, 0, 0]}},
      {"id": "right", "fields": {"objectId": 12005, "at_cm": [350, 0, 0]}},
      {"id": "beam", "fields": {"objectId": 12005, "at_cm": [0, 0, 300], "scale": [7, 1, 0.3]}}
    ]
  },
  "operations": [
    {"op": "place_assembly", "assembly": "frame", "id": "gate-a", "at_cm": [50350, 51000, 1200]},
    {"op": "place_assembly", "assembly": "frame", "id": "gate-b", "at_cm": [52000, 52000, 1200], "yaw_deg": 90}
  ]
}
```

Each part's `fields.at_cm` is its pivot offset from the assembly origin.
The engine scales and rotates the mesh about its native pivot, applies
the part offset, rotates the whole assembly about its local origin
around +Z, then translates by the copy's `at_cm`. Copy yaw defaults
to 0 degrees. The part fields accept the same model, scale, orientation,
zone, role and source as `add`. The copy ID sets the assembly field and
forms the prefix of each placement ID, such as `gate-b/left`. Local IDs
must be unique within the definition and cannot contain `/`. Parts expand
in definition order at the location of the copy operation.

Later operations can edit individual parts by their generated IDs.
ID collisions point to the source part. Copies and arrays share the
10,000-placement expansion limit. The normal map budgets, object profile
and approved road rules apply to generated parts.

## Verify a saved map

Read the command exit code and the requested check statuses. `data.valid: true` only means that the native map itself is structurally valid: a wrong position can still give exit 2 (findings) and a failed check. For automation, require exit 0 and all requested checks to pass.

Run `pugc --json verify map.pugc checks.json --meshes work/parts.zip`.
The command reads the binary and its companion JSON once, validates the
map, then reports each geometry check against the same `pugc_sha256`.
Use `--receipt` to specify a companion file explicitly. Maps without one
use placement IDs such as `objects[0]`.

The gate demo in the README can be checked with this request.

```json
{
  "schema": 1,
  "checks": [
    {"id": "opening", "type": "gap", "anchor": "gate-a", "other": "gate-b",
     "axis": "+X", "expected_cm": 600, "support": "terrain", "tolerance_cm": 1},
    {"id": "gate-envelope", "type": "bounds", "ids": ["gate-a", "gate-b"],
     "expected_cm": [[50564, 50989, 1064], [51276, 51045, 1361]],
     "tolerance_cm": 1}
  ]
}
```

Use a unique ID for each check. A gap uses the same opposing support
planes as `measure-gap`. The axis defaults to `+X`. Set `support` to
`terrain` or `water` to check contact at both placements within the
same tolerance. A bounds check compares the enclosing box of the listed
mesh instances with the expected lower and upper XYZ corners. All values
use game centimeters and the default tolerance is 1 cm.

A `position` check reads a saved pivot directly from its game record.
Use `{"id":"end","type":"position","instance":"rail-1-9","expected_cm":[51800,51600,1200]}`.
Each coordinate must be within `tolerance_cm` of its target. This check
works in the base installation. If a mesh check in the same request lacks
geometry, the response also includes the completed position checks.

Use `clear_volume` to check whether a corridor or opening is occupied.
The same check can run inline in `compose`. Discover supported types in
`pugc --json capabilities` under `data.check_types`.

```json
{
  "schema": 1,
  "checks": [
    {"id": "gate-center", "type": "clear_volume",
     "min_cm": [50300, 50900, 1201], "max_cm": [50400, 51100, 1399], "tolerance_cm": 0}
  ]
}
```

The corners define an axis-aligned box in game XYZ centimetres. The
nonnegative tolerance defaults to 0 and moves each face inward by that
many centimetres. Use finite values and leave positive size on all three
axes. A surface that touches only the boundary is allowed.

The command uses static placements from the decoded map and transforms
triangles with the saved scale, rotation and native pivot. It uses
conservative mesh bounds to eliminate distant placements and tests the
remaining triangles against the interior. A closed solid mesh that
encloses the box also counts as an obstacle. Provide a readable native
mesh ZIP and install the `[geometry]` extra. Catalog dimensions and
pivots alone provide insufficient evidence to rule out a missing mesh.
The result describes the native meshes of static placements. Terrain,
devices and in-client collision and movement are outside this check.

The row includes the check `id`, `obstacle_count` and up to ten
`obstacles` in ascending `instance_id` order. Each obstacle has
`instance_id`, `object_id`, `source_ref` and a `reason` of `triangle_intersection`
or `encloses_volume`. For a saved map, use the [source reference](#pick-a-pixel)
to find the editable placement even if the receipt was absent.
With `compose --details`, an obstacle added by the
recipe includes `origin.operation`, such as `operations[2]`. Array
placements add `origin.array_indices`, and copies add the definition
path in `origin.part`. Imported placements retain their receipt IDs.

When coverage is partial, the row returns `unavailable` and lists
unresolved placements in `missing_geometry` with their instance IDs,
object IDs and diagnostic codes. Known obstacles remain in the result.

Each check returns `pass`, `fail`, or `unavailable`. Code 2 reports
failed conditions. Code 4 reports incomplete coverage and retains results
for conditions the command could check. A map or checks file that fails
validation stops the run before geometry checks.

[Runnable gate repair](../examples/clear_volume/demo.py) · [Acceptance results](ACCEPTANCE.md#gate-clearance-and-reusable-frames-for-issue-10)

## Asset bundle

`fetch-assets` takes one of `--project`, `--ids`, and `--ids-file`.
The ID file can be a JSON array of integers or text separated by whitespace
and commas. `--meshes` and `--textures` specify local ZIPs and override
files from `PUGCTHREEJS_ASSET_DIR`. Use `--bindings` to specify exact texture
paths for individual materials.

The packaged texture aliases and alpha-test flags come from the
[pugc-editor dump at `3bd69a1`](https://github.com/PlzDntKilMeh/pugc-editor/tree/3bd69a10c3ad9ebe8f9aa44964a36784b7bce29b/dump),
the same revision as the full texture ZIP. A supplied ZIP can override
either index with `_material_texture_aliases.json` or
`_material_render_flags.json` at its root.

`data.models` lists mesh availability and bindings by `objectId`.
`material_counts` reports slot counts, usable images, alpha requirements,
and binding sources. `geometry_coverage` and `material_coverage` can
have different results. `--summary` keeps the detailed rows in the
published ZIP while returning counts and a sample of diagnostics.

Missing assets return code 4. `artifacts.archive` names the ZIP written
by the current run, including usable partial results. An existing partial
ZIP is replaced when the new result has all requested meshes.
`publication` reports the state and SHA-256 of the published or preserved
file. A complete ZIP can be replaced by a material-only partial result
with `--replace-with-partial`. `--allow-partial-materials` returns
success for a published ZIP with all meshes and retains the diagnostics.

A legacy bindings JSON maps exact slot names to texture paths. A schema 1
file can scope an override to a model that shares a slot with other models.
Paths are ZIP entries. Optional `source_revision` pins the override to
the selected asset export. The resolver reports unmatched and shadowed
keys, and distinguishes editor aliases, user-supplied values, reviewed
values, and suggestions. `strict` uses exact paths and aliases,
`suggest` also reports candidates, and `best-effort` can apply catalog
guesses with their original confidence.

```json
{
  "schema": 1,
  "models": {
    "16058": {
      "TslGame/Content/Blueprints/Mod/Object/ProxyAssets/Material/MI_Baltic_Container_Box_A_Masked_LOD2_Proxy": {
        "texture": "textures/container.webp",
        "alpha_mask": "textures/container-cutout.png",
        "alpha_test": 0.5,
        "reviewed": true
      }
    }
  }
}
```

Cutouts use a texture's original alpha when present or a supplied
`alpha_mask` for an RGB texture. The bundle stores the mask as a PNG
and uses the same cutoff for the frame and its pixel index. A missing
source mask is reported as `alpha_mask_missing`.

## Asset search and placement bounds

`search` matches whole tokens and documented synonyms. Add
`--substring` to include partial tokens. `--compact` keeps counts
and drops per-material rows. Use `--offset` with `--limit` for
another page. `asset ID --meshes ZIP` reports signed `bounds_cm`
in native game XYZ about the pivot. The card uses the same material
resolver as the renderer and shows whether each texture path exists
in the selected archive. Unverified building access produces
`house_scale_unknown` when the scale differs from the native scale.

## Site and camera

`area XMIN YMIN XMAX YMAX` uses game centimeters. For the island, the
default computes extrema from triangles, including intersections with
the rectangle's boundaries. `--map project.json` or `--map map.pugc`
adds placed meshes from `--meshes`. The available `--surface` modes
are `terrain`, `placements`, and `top`. With a map, the default is
`top`, the highest surface across terrain and placements.
`--surface placements` works at any game XY coordinates. `--ids`
filters by instance ID. `--z-range-cm MIN MAX` limits intersection
elevation. The water level is reported separately as `water_z_cm`.

For placed meshes and requests with `--grid`, `--samples`, or
`--z-range-cm`, the tool samples the highest elevation at the center of
each cell. `--samples` sets the number of cells along the longer side
and defaults to 128. The JSON response includes `min_z_cm`, `max_z_cm`,
`height_range_cm`, and extremum coordinates. For sampling, these values
describe the grid points. `--grid` adds the X and Y axes and a Z matrix
with `null` for empty cells. Code 4 means incomplete coverage or missing
meshes. `--out site.png` adds a height map in `artifacts.top_view` with
X pointing right and Y down. `sampled_surface_water` counts samples
below the water level, at or above it, and outside coverage. The map
marks the sampled boundary at Z = 0 cm.

`compose` and `verify` accept `walkable_route` and
`footprint_support` checks. Use `walkable_route` with a polyline at
the expected foot height, corridor width, standing clearance, and
maximum step. Optional `step_cm`, `support_band_cm`, and
`max_slope_deg` control sampling. `terrain: true` adds the island.
The report identifies unsupported samples, steps, and obstructions
with placement references. `footprint_support` samples signed
terrain clearance under a selected instance. `clear_volume`
accepts `exclude_ids` for intentional contacts. These checks
report the render-mesh source and unknown client collision status.

```json
{"id":"entry","type":"walkable_route","points_cm":[[50000,51000,1064],[50300,51000,1064]],"width_cm":90,"height_cm":175,"max_step_cm":12,"terrain":true}
```

`preview` accepts an `--eye-cm X Y Z` and `--target-cm X Y Z` pair.
`--fov-deg` sets the vertical field of view and defaults to 50°.
`--roll-deg` sets camera roll. `--clip-cm NEAR FAR` sets the near and
far planes. `--ortho-height-cm` sets the orthographic frame height in
place of FOV. `--size WIDTH HEIGHT` sets resolution and aspect ratio.
`camera_pose` returns reusable settings for `preview --camera-file pose.json`.

Textured preview accepts an asset bundle through `--meshes` or the
full texture pack through `--textures`. It also finds the full texture
pack in `PUGCTHREEJS_ASSET_DIR`. For `preview`, `flythrough`, and `compare`,
`--textures` or `--bindings` enables textured mode by default. An explicit
`--mode` selects the mode. Use `--mode textured` to render from a bundle
passed through `--meshes` or from the default texture pack.

The response reports `geometry_coverage` for meshes and
`material_coverage` for texture bindings, images, and alpha channels
on loaded meshes. Geometry mode reports `material_coverage: not_requested`.
Incomplete coverage returns code 4 with the rendered PNG and diagnostics.
With complete geometry, a requested pixel index remains usable for the
rendered frame even when materials are incomplete.

`--focus ID_OR_ASSEMBLY` fits the selected bounds with a margin.
`--view approach` can choose a different sight line when the target
is obstructed. `--frame island` and `--frame all` include the
starting island in framing, and an empty map falls back to the island
when available. `--contact-sheet FILE.png` renders overview, top,
and approach views. `--report FILE.json` records camera bounds,
material evidence, input hashes, and the render fingerprint.

`--style presentation` adds lighting and shadows, while
`--style material-check` marks missing images with a distinct
material. A `--render-profile` JSON can specify `style`, `exposure`,
`sun_azimuth_deg`, `sun_elevation_deg`, `sun_intensity`, `shadows`,
`fog_cm`, and `water_color`. The render profile and camera pose
are recorded independently of the map.

## Pick a pixel

For a single confirmed pixel hit, add `--source-ref-out new-ref.json` to that same `pick --pixel X Y` command to export its exact source reference. A miss, stale frame, ambiguous panel or existing destination writes nothing. Then use `pugc --agent inspect imported.json --source-ref new-ref.json`.

```sh
pugc --json preview bare.pugc --meshes parts.zip --no-island --camera-file camera.json \
  --size 192 108 --out view.png --pick-index view.pick
pugc --json pick view.pick --frame view.png --pixel 96 54 > hit.json
pugc --json import bare.pugc editable.json
pugc --json inspect editable.json --source-ref hit.json
```

The optional `--pick-index` adds `artifacts.pick_index` alongside
`artifacts.frame`. The format version is available as
`capabilities.data.pick_index_schema`. Schema 1 stores PNG dimensions and
SHA-256, the map or project SHA-256, a placement table, and a zlib-compressed
plane of 24-bit surface IDs in PNG row order. The indexed PNG records the
index identity in a text chunk so that visually identical frames can
still refer to different maps or placement IDs.

`pick` queries the pair offline in the base installation. Supply
integer coordinates measured from the upper-left corner of the original
PNG. Each coordinate selects the centre of that pixel. The index uses the
same camera, clipping planes, depth and material alpha tests as the
colour frame. The result's `kind` is `placement`, `terrain`, `water` or
`background` for complete coverage.

A placement on a saved map includes its `instance_id`, catalog
`object_id`, and a `source_ref` containing `pugc_sha256` and the zero-based
`record_index` in the binary's `objects` array. A draft hit uses the
project's placement ID. Save the full placement response or the
`source_ref` object from a `verify` obstacle and pass that file to
`inspect --source-ref`. The result returns one placement with its current
`id` in `data.placements` and gives the revision in
`data.project_sha256`. Use both values for a targeted `compose` operation.
The reference survives reordering in an imported project. For projects
imported before record indices were saved, resolution uses the original
binary at its recorded import path and a unique matching original record.

| Diagnostic | Exit | Action |
| --- | ---: | --- |
| `pick_pixel_out_of_bounds` | 1 | Select a pixel inside the PNG. |
| `pick_frame_mismatch` | 2 | Supply the PNG from the same render as the index. |
| `invalid_pick_index` | 1 | Regenerate the PNG and index. |
| `pick_coverage_partial` | 4 | The frame returns `kind: unknown` and `coverage: partial` when a mesh is missing. Render again with a complete archive. |
| `source_ref_map_mismatch` | 2 | Use a project imported from the referenced binary. |
| `source_ref_not_found` | 2 | Inspect the current placements or reimport the source map. |
| `source_ref_unconfirmed` | 4 | Restore the source map at its import path or reimport it. |

[Runnable pixel repair](../examples/pixel_pick/demo.py) · [Acceptance results](ACCEPTANCE.md#pixel-picking-and-targeted-repair-for-issue-12)

## Camera paths

`flythrough --path flight.json --out flight.mp4` accepts keyframes with
the same camera fields plus `time_s`. Time starts at zero and increases.
The projection stays consistent throughout the flythrough. `linear`
interpolates parameters between keyframes. `smooth` smooths the position
and aim at joins. The final frame uses the final pose. The MP4 path is
returned in `artifacts.video`.

```json
{
  "fps": 30,
  "interpolation": "smooth",
  "keyframes": [
    {"time_s": 0, "eye_cm": [49700, 50500, 1450], "target_cm": [51000, 51000, 1150],
     "fov_deg": 55, "roll_deg": 0, "clip_cm": [10, 200000]},
    {"time_s": 3, "eye_cm": [51100, 50300, 1700], "target_cm": [51000, 51000, 1150],
     "fov_deg": 45, "roll_deg": 2, "clip_cm": [10, 200000]},
    {"time_s": 6, "eye_cm": [51700, 51900, 2000], "target_cm": [51000, 51000, 1150],
     "fov_deg": 50, "roll_deg": 0, "clip_cm": [10, 200000]}
  ]
}
```

## Example responses

```json
{"schema":1,"status":"ok","exit_code":0,"data":{"gap_cm":600,"tolerance_cm":1,"coverage":"complete","fits":true},"artifacts":{"report":"/work/measurement.json"},"diagnostics":[]}
```

```json
{"schema":1,"status":"error","exit_code":5,"data":{},"artifacts":{},"diagnostics":[{"code":"revision_conflict","message":"Project SHA-256 changed.","action":"Read the current project and prepare a fresh request.","severity":"error","path":"/work/project.json","field":"base_sha256","instance_id":null,"object_id":null}]}
```

[JSON Schema for projects, receipts, batch edits, verification requests, and responses](schemas/game-space-v2.schema.json)

## Compact agent CLI (agent/1)

Put `--agent` **before** the command. It emits one compact UTF-8 JSON
envelope with `schema: 1` and `data.view: "agent/1"`. Outcome and exit
codes match `--json` for the same operation; `--json` remains the full
interface. A report-path or publication failure is itself an error. Use
`pugc --agent capabilities` to get a first command, units, local resource
presence and separately identified untested capabilities. It does not launch
Chromium. Discover one operation or check without loading the whole schema:

```sh
pugc --agent schema compose --op array
pugc --agent schema compose --op place_assembly
pugc --agent schema verify --check walkable_route
pugc --agent search wall --limit 8
pugc --agent inspect col.json --list --limit 20
```

For each search/inspect row, copy `shared` and add the values named by
`columns` in the same order. `missing`, when present, is an array of
zero-based `[row,column]` positions to leave **absent**. A `null` value
without an entry in `missing` remains `null`; neither zero nor an ID's type
changes. Search uses `total`; inspect uses `matches`. Both set
`next_offset` to null on the last page. `approx_cm` contains whole-centimetre
catalog estimates, not exact placement geometry. An inspected transform is
game-space `at_cm`, `rotation_xyzw`, and `scale`; values are not rounded.
For the full selection card, use `pugc --json asset ID` with the same
profile/ZIP options; for the full placement use
`pugc --json inspect PROJECT --id ID`.

Request details **before** a command that might mutate files. The report records
the current command's raw response and exit code, including refused requests and
unavailable resources. A legacy `clear_volume` response shows at most ten
obstacles; a newly recorded full agent report includes all known obstacles.
Unknown geometry remains separate from observed obstacles. Reports are local,
saved atomically, and reject collisions with inputs and command artifacts.

```sh
pugc --agent --full-report walk.json verify col.pugc checks.json --meshes route-meshes.zip
pugc --agent report walk.json --check walk --offset 0 --limit 3
pugc --agent report walk.json --check walk --field samples --offset 126 --limit 3
pugc --agent report volume.json --check gate --field obstacles --offset 11 --limit 1 --source-ref-out obstacle.json
pugc --agent inspect imported.json --source-ref obstacle.json
```

`report` performs no verification or edits, and an opened page returns
its own status plus `original_exit_code`, `returned`, `recorded`, `total`
and `next_offset`. `--field` is a slash-separated path relative to the
selected check or the full response (e.g. `data/changes`, `data/results`,
`diagnostics`). Exported `source_ref` values are exact; the destination
must be new. Without a saved report, a read-only query can be inspected via
`--json`; do not reapply a change just to obtain its output. For existing
maps, receipts, projects and frames, inspect the artifacts that already exist.
Some commands with open-ended external inputs or generated output trees
(e.g. `blender`, `compare`, `fetch-pack`) do not support `--full-report`.
[Addressed placement snapshots and patches (Scene IR v1)](SCENE-IR.md)

## Review and transform a selection

Use a geometry-first overview when names are absent, including an import
without its receipt. Rows are proposals: same model, equally spaced axis-aligned
pivots at a common cross coordinate and elevation. A gap separates runs; other
geometry remains unexplained. The CLI does not infer a viewpoint, `near`/`far`
roles, stable scene keys, or original-record identity from those proposals.

```sh
pugc --agent inspect bare.json --summary
pugc --agent inspect bare.json --summary --row ROW --expect-project-sha256 REV   --save-selection chosen.json
pugc --agent inspect bare.json --row ROW --list --limit 20
pugc --agent inspect bare.json --near KNOWN_ID --radius-cm 400 --list
pugc --agent inspect bare.json --assembly Colonnade --group-by objectId
pugc --agent schema edit --op transform_set
```

Use the exact row ID and revision returned by the same filtered overview.
The summary covers all selected records, and `--list` pages exact placements.
Model groups are `[objectId,count]`; budget counts are profile weights, with
`budget_complete` reporting whether every selected record is priced. A
selection file stores IDs, poses, query, revision, fingerprint, and genuine
imported source references where available. It is a snapshot, not a new
placement ID. An observed `source_ref` still resolves through the normal
`inspect --source-ref` workflow.

One operation in an `edit` or `compose` request can use that saved file:

```json
{"op":"transform_set","selection_file":"chosen.json","expect_count":50,"translate_cm":[0,100,0]}
```

Alternatively:

```json
{"op":"transform_set","select":{"assembly":"Colonnade","bounds_cm":[49000,51500,0,61000,51700,3000],"by":"pivot"},"expect_count":50,"translate_cm":[0,100,0]}
```

Selectors combine `ids`, `objectId`, `assembly`, `role`, `zone`, and
`bounds_cm` with AND. Specify `by: "mesh"` for mesh AABB intersection and
supply verified local geometry; unavailable geometry prevents the operation.
The default `by: "pivot"` is authoritative even when a mesh ZIP is supplied.
Set `expect_selection_sha256` to pin a filter's saved membership and poses;
a `selection_file` already verifies that evidence against the current revision.
Relative filenames are resolved from the command's working directory.

The selection is frozen once at its operation index, after preceding adds or
edits (including `array` and `place_assembly`). An additional `yaw_deg` requires
`center_cm`: yaw is applied around world +Z before `translate_cm`. The operation
preserves scale, unmodified metadata and record order, and rejects the entire
selection if it contains a device or an approved road. Dry-run before applying.
A detailed compose obstruction can show both the generating operation and
`last_operation` without changing the saved map or receipt's identity fields.

## Frame observations

`preview --pick-index` embeds a binding in the original PNG and records the
PNG, exact map, camera, mesh, material and render-profile hashes where
available. These checks bind artifacts to each other; they are not a third
party's signature or a visual-quality score. Existing pairs remain readable.
Use the unedited original PNG and pass `--map` (or `--expect-pugc-sha256`)
to reject an otherwise valid pair from a previous map. Camera and profile
constraints are available as `--expect-camera-sha256` and
`--expect-render-profile-sha256`.

```sh
pugc --agent pick before.pick --frame before.png --map col.pugc   --rect 144 68 176 112 --limit 3
pugc --agent pick before.pick --frame before.png --visible gate-b   --min-visible-px 100 --within 0.25 0.25 0.75 0.75
pugc --agent pick before.pick --frame before.png --rect 144 68 176 112   --limit 1 --source-ref-out selected.json
pugc --agent inspect imported.json --source-ref selected.json
```

The origin is top-left. Rectangles and visible bounds exclude their right
and bottom boundaries. `sample_px` is a known occupied integer pixel;
`center_px` averages pixel centers (the center of pixel `[0,0]` is
`[0.5,0.5]`). Fraction of area = visible pixels divided by the queried
rectangle area, **not** by the object's silhouette. `--within` is normalized
to the full frame; its fraction divides by that object's visible pixels.
Rectangle results rank visible placements by pixels then ID. Surface counts
separately cover background, terrain and water. `placements_px` includes
placements beyond the current page. `--json` rows contain exact
`source_ref` values; `--agent` shares `data.pugc_sha256` and gives each row's
`record_index`. Exporting a row writes the full reference.

`--visible` distinguishes an unknown ID (code 1), zero visible pixels on
complete data, and missing geometry (unavailable, code 4). A mandatory
pixel threshold is code 2 when the measured count is below it. Ordinary
queries measure the recorded render; for material-sensitive cutouts use
`--require-alpha`. A geometry-only, older, unknown-alpha, or material-incomplete
index does not certify cutouts. The ID pass is not a quantitative measurement
of partially blended surfaces or of optical transparency. Old indices without capture provenance also do
not certify a fixed-camera threshold. These are visual observations, not
game collision or proof of why a hidden prop is hidden.

Render a target alone with the same camera to recover the visible fraction of
its **full silhouette** and identify which visible surfaces cover its pixels:

```sh
pugc --agent preview col.pugc --no-island --meshes parts.zip   --eye-cm 48800 51000 1300 --target-cm 50000 51000 1300 --size 320 180   --out view.png --pick-index view.pick --mask-id gate-b --mask-out gate-mask.png
pugc --agent pick view.pick --frame view.png --visible gate-b   --mask-frame gate-mask.png --mask-index gate-mask.pick
```

A mask from another revision, camera, resolution, profile or placement is
refused. Zero mask pixels have no silhouette fraction. No occluders are
guessed without this separate capture. `--annotated` and
`--zoom X0 Y0 X1 Y1 --zoom-out CROP.png` write derived, unpickable copies;
they never replace the original. `--contact-sheet sheet.png` writes original
PNG/index pairs for each panel and `sheet.panels.json`. Use
`pugc --agent pick sheet.panels.json --frame sheet.png --contact-sheet
--pixel X Y` for a panel click. Captions and margins yield background;
area measurements belong on the original panel. Mask, crop, and contact
sheet outputs have no world-coordinate/depth payload.
### Find and transfer terrain sites

```sh
pugc --json area 52000 49500 58000 53000 \
  --sites examples/terrain_sites/pavilion.json --sites-report sites.json --out sites.png
pugc --json site-frame sites.json A --expect-report-sha256 "$REPORT_SHA" \
  --assembly pavilion --id pavilion-a
```

`--sites` searches an explicitly bounded game-XY rectangle, initially evaluating a
sampled height grid. The request specifies the footprint in centimetres, 0°/90°
orientations, a hard relief cap, minimum ground elevation (never below water in
the dry footprint), centre separation, and preference for flatness or nearby
shore. `step_cm` controls window centres, `--samples` controls the preview grid,
and `exact_budget` limits confirmation work. The search refuses over 20,000
windows; up to three options are returned. An exhausted lattice is not a
continuous search, and hitting the exact budget or result limit leaves explicit
unprocessed windows. The candidate ranking is not a global optimum.

Every accepted option is measured from clipped triangles, including all four
edges. Missing terrain is not water. Distance and direction reference the nearest
confirmed ground contour **inside** the search bounds, not roofs, inferred
coverage, or the entire island. A missing contour gives an unknown distance.
The report includes candidate bounds and full-precision Z, reasons for refusals,
and source hashes. Select a label from that exact report; `site-frame` gives an
assembly transform with its origin Z at the highest clipped dry ground. Author
the assembly around its intended footprint and account for each native asset's
pivot. Then check actual support and access on the saved map. Results with no
matching option return exit 2; missing meshes prevent declaring clearance.

With `--map BASE.json --meshes ARCHIVE.zip` (or a PUGC with its matching receipt),
supply `clearance_cm` in the request. The check rejects a transformed static
render mesh entering the usable prism, conservatively from minimum ground Z up
to maximum ground Z plus the requested clearance. It is not a check of the PUBG
collision mesh, of an elevated floor, or of a route. Missing placement meshes
are not considered clear. Supply the same source and mesh archive to
`site-frame` for a checked report. Without a map, no obstacle claim is made.

Pier searches have a distinct schema-1 mode, illustrated by
[`examples/terrain_sites/pier.json`](../examples/terrain_sites/pier.json).
`footprint_cm` is the dry entrance; `deck_cm` is a separate contiguous rectangle
along local +X, which must span confirmed dry/underwater ground. This does not
reduce the dry half's relief requirement. Deck elevation, support lengths,
transition grade, and approach from beyond the dry footprint remain separate
design/verification decisions. Run `walkable_route` from the landward side,
across the actual entrance, and also inside the constructed deck to distinguish
a broken connection from a usable internal route.

Run [the native replay](../examples/terrain_sites/verify_native.py) with a
public CLI, pinned island and full mesh archive to regenerate the demonstration
and independently verify the assembly transferred to A/B.

### Fixed plan, axonometry and eye-level viewsets

```sh
pugc --json viewset plaza.pugc --expect-pugc-sha256 "$MAP_SHA" \
  --spec examples/signed_viewsets/cameras.json --meshes ARCHIVE.zip --out plaza-views
pugc --json viewset-check plaza-views/viewset.json --map plaza.pugc
pugc --json viewset-check plaza-views/viewset.json --map plaza.pugc \
  --other revised-views/viewset.json --other-map revised.pugc
pugc --agent pick plaza-views/plan.pick --frame plaza-views/plan.png --map plaza.pugc --pixel 345 125
```

The capture spec freezes one resolution and one explicit light/exposure
configuration. The plan is a vertical orthographic camera, axonometry an oblique
orthographic camera, and the eye camera a level perspective camera at declared
ground elevation plus eye height. Ground elevation is supplied by the caller,
not a terrain or collision claim. The full set has exactly three named slots;
comparison never treats them as interchangeable. Use the same spec again after
an edit instead of fitting cameras to the new scene.

A new directory contains original PNG/index pairs and a manifest. Each indexed
original embeds the slot and the matching contract digest. The manifest records
the exact saved map SHA, PNG/index hashes, cameras, effective light settings,
renderer bundle, browser version, geometry/material inputs and coverage. These
hashes bind the inputs to the recorded outputs; they are not third-party
signatures or proof of identical hardware/pixels across machines.
`viewset-check` validates original pairs offline without launching Chromium; it
can also constrain the exact saved map and manifest revision. Two sets pass the
capture-condition comparison only if their contracts match; the maps themselves
may differ. A missing material/geometry is shown as an unavailable view for
comparison; no pass for a missing view. A fatal renderer error never publishes a
replacement set. Geometry-only capture explicitly does not request materials.

Use the original for picking, not an annotated copy. As with a standalone frame,
a pixel from another revision or projection is not interchangeable with the
indexed original. A background pick has no placement reference. After a
receiptless import use the returned `source_ref` with `pugc inspect PROJECT
--source-ref REF.json`; it identifies a record of that exact map, not a stable
index across revisions. If an edit conflicts, reacquire the target in new
originals and check its identity/pose before retrying. Standalone native
target-only masks remain usable with these originals when rendered with the
same camera, profile, map and resources.

Capture and pick observations, geometry verification, and composition judgments
are separate. Pixel coverage is not collision, and viewset status never scores
aesthetics. The receiptless five-bench Chromium replay and two-assessor blind
packet procedure are described in [the acceptance protocol](ACCEPTANCE.md).

Static ring/path assembly layouts and independent route export: [Repeat guide](REPEAT.md).

### Irregular static copies

`scatter` uses the existing named `assemblies` in an ordinary compose
recipe. Set an explicit XY polygon, slot count, seed, minimum center
distance, support, and optional exclusion boxes. In the
[complete example](SCATTER.md), twelve static assemblies avoid a 300 cm
corridor, seat rigidly on verified terrain, and keep stable
`grove-SLOT/PART` placement IDs.

## Reconstruct an XYZ point and recheck support

Depth is opt-in, on the original unedited PNG only:

```sh
pugc --agent preview map.pugc --camera-file entry.json --size 640 360   --out entry.png --pick-index entry.pick --pick-depth
pugc --agent pick entry.pick --frame entry.png --pixel 320 280 --point --out point.json
```

The two attachments of a single WebGL pick draw record a surface ID and
32-bit window depth from the same fragment. The original cutout and depth
tests decide which fragment writes both. Depth index schema 2 binds both
compressed planes to the original PNG and records the actual renderer
projection/view matrices, near/far planes, and per-placement local transforms.
Without `--pick-depth` the index remains schema 1 and contains no depth.
The base wheel reads both offline; older indexes still support ordinary ID picks.

The returned `point_cm` is the selected pixel's center reconstructed in
game XYZ (Z up); `local_point_cm` is relative to the selected model's native
pivot, with its captured rotation and scale undone. Source references
still mean the original record, not the surface position. Background has
no point; water can have an XYZ but is not a support candidate. Normals
are not inferred. Unknown geometry, missing depth and uncertified cutouts
when `--require-alpha` is supplied are explicit refusals.

The numerical `error_estimate_cm` is sensitive to depth precision and the
clip range. It includes a conservative allowance for the validation renderer;
it is not a universal mesh error guarantee. Use a near/far range that fits the
scene; the default `--max-error-cm 1` rejects a point whose estimate is too
large instead of publishing a point file. A `--point` query may also pin the
map, exact camera, or profile using the existing `pick` constraints.

To seat an explicit static prop on that same observed terrain or static mesh,
supply the original matching mesh ZIP and the current authoring project:

```sh
pugc --agent place imported.json bench-new 16052 --assembly Gallery   --point-file point.json --point-anchor bottom-center --meshes parts.zip --dry-run
pugc --agent place imported.json bench-new 16052 --assembly Gallery   --point-file point.json --point-anchor bottom-center --meshes parts.zip
```

The new model's rotated/scaled AABB bottom center is the specified anchor.
Its XY is transferred, then a 7×7 grid over the low-vertex footprint samples
the same source mesh or terrain for elevation. A missing sample, wrong
surface, different mesh archive or relief beyond 1 cm stops the placement
without writing. The diagnostic shows sampled support, not clearance, route
access or in-game collision. Run the corresponding checks on the written map
before use. The operation checks the original artifacts and rejects a changed
scene before applying; it never treats an old pixel as a point on a new map.
`--point-map` can locate the unchanged captured binary after moving files.
A separately chosen absolute XYZ is possible through the existing `--at-cm`
interface; it is not implied by any stale point reference.
### Vertical native span

For a post between already placed lower and upper references, use ordinary
`span` with `"stretch":{"axis":"Z","range":[1,2]}` and a top-level fixed
`"yaw_deg":37`. The two target points must share game XY, and the local
references must differ only in Z and have the same order. Any supplied
endpoint normals must be vertical. X/Y scales remain unchanged; Z is
quantized to the current placement profile within the explicit range.
A large endpoint tolerance does not authorize a tilted support. The
operation does not move the deck, canopy or other target placements.
Use independent native `joint` witness checks for the saved geometry;
coincident anchors alone do not establish surface or client contact.
Horizontal X/Y span retains its original derived-yaw behavior.

## Ground intent for original maps (sector.17.5)

`pugc init PROJECT --name NAME [--ground-mode MODE]` starts ordinary schema-2
CLI projects as `undecided` unless explicitly native-island, independent-ground
or above-island. `pugc ground-mode PROJECT` describes the choice; change it
with `--set MODE --expect-project-sha256 <current digest>`.
This optional author field stays outside the PUGC game payload; normal
schema-2 builds/imports carry it in the companion. Without that companion
intent is unknown, not inferred. The Python author entry `new_game_project(name, ground_mode=...)` has the same undecided default. Legacy and guarded manual-reference init do
not get an automatic mode. Bare `area` remains the legacy island survey.

`area … --map PROJECT_OR_PUGC` with no explicit source measures terrain for
native-island and placements only for independent-ground/above-island. A new
undecided map needs a decision or an explicit source. Existing unmarked maps
keep the old top-of-both semantics. Explicit `--surface terrain|placements|top`
is a separate observation, not a change of ground intent. Placement IDs scope
an authored floor; in a multi-storey stack also use its known Z band. The
highest sampled triangle is not walkability. `area --sites` is a native
site search; on a self-supported/undecided map it requires explicit context
`--surface terrain`. `walkable_route` with `terrain:false` does not borrow
terrain support. Check physical intersections, spawns, bounds and client play
separately. See [author workflow](../creator/ORIGINAL-MAPS.ru.md).
