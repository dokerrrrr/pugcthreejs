# Working with PUBG UGC maps

**Explicit requests required:** Do not add gameplay devices or configure map settings unless the user explicitly requests that specific action. A general request to create, edit, or improve a map does not authorize either action. Preserve existing devices and map settings unless the user explicitly asks to change them.

**Original maps: do not choose the island by default.** Read [the 1–2 author concept/vertical-slice workflow](creator/ORIGINAL-MAPS.ru.md). Original init starts undecided. Select native-island (actual terrain), independent-ground (authored relief/floors unrelated to the island), or above-island (authored floors with deliberate siting over the island). Do not fit all ideas to the island, assume a flat elevated platform or add an island connector. Make art from player eye height before native blockout; approve one native slice before distributing districts. This is not a replacement for the manual reference workflow.

**Map author, not toolkit developer?** Start with [the short creator card](creator/START.ru.md). A textured remake can use the portable `creator/remake.py` with the installed wheel. Keep developer reviews and past solved challenges out of a new author’s prompt.

**Checking accidental primary gaps?** Use [the scoped scan-gaps guide](docs/SCAN_GAPS.ru.md). Opt in only at late QA. Reuse authored walkable_route checks and approved primary assembly/baseline pairs, or an explicit registered design. No scope or intent means incomplete, never a pass. Never auto-fix the review-only queue.

## Choosing stock and building something new

For a player-visible underside check `pugc --agent atlas undersides --status flagged` and the `underside` field. Separate partial loss, uncertain sheet materials and excluded buildings; ordinary previews draw both sides. See [scope and evidence](docs/UNDERSIDES.ru.md).

Use the [offline atlas](docs/PROP_ATLAS.ru.md) to separate original identity from a new role.
When the user names a specific object, check `pugc --agent atlas find "blue metal barrel" --mode literal --single`.
For an unfamiliar construction, describe the visible parts first, then look across the entire stock
by proportions, finish and openings. For example, `pugc --agent atlas find ring --mode form --blind --size-cm 200 200 50 --min-opening-cm 55 55 --sheet rim.png`.
Use `atlas parts` to compare multiple roles independently. Reopen a candidate with
`pugc --agent atlas show ID --scale X Y Z --sheet check.png` and inspect the actual images.
Compare fitted poses, hidden bulk, texture stretch and giveaway details from each exposed direction.
A sampled rectangle or gap never cuts away geometry or proves clearance. The author chooses each part and pose.
For a novel assembly, test alternatives in the same cameras before repeating it.

## Embed props deliberately

Use as little of a prop as the design needs. Sink posts into a deck, hide brackets
inside a wall or expose just a rim. Deep overlap is fine. Do not leave artificial
gaps, squash a useful model or spend extra props just to separate bounding boxes.
Check seams, flicker and the far side from reachable views. Check required openings,
headroom and paths with the full meshes. A visible projection or a narrowed route
can be intentional, e.g. a ledge or cover. State the intended effect in the design
notes or a visual choice's `reason`, keep it and verify the remaining route.
Never waive a required check to explain away an accidental obstruction.

Try `pugc --agent atlas show 16087 --side +x --expose-cm 6 --backroom-cm 25`.
In original projects, negative `gap_cm` embeds with `place_relative` or `attach`.
In manual reference work, choose the pose explicitly or use a parallel front
anchor with `expose_cm` and the full model depth.

## All external 3D reference work: explicit native placements only (.16)

BSP / OBJ / GLB and other supported scenes, placed source props and NAV are for viewing,
measurement and independent route checks. Never loop over source features or measured
rectangles to emit a native map, including by writing a replacement script.
Author one named native asset at one game point or explicitly chosen image pixel per record.
A batch of individually authored choices or a move of explicitly named existing pieces is fine.
Open source images before choosing what to build. Use `reference visual-init` for a guarded
native project; do not route reference work around it using an ordinary procedural project.
The old planning, fitting-to-recipe and automatic draft paths are not part of this version.
`visual-match` is a catalogue comparison, not a provider of executable choices.

## High-fidelity remakes: visual-first, with actual iterations

For a request to recreate a location with high visual quality, many varied
source renders and iterative visual comparison are the primary authoring method.
Do not use BSP triangles, coplanar groups, ray-hit scores, a catalogue thumbnail,
or successful NAV routes as a substitute for looking at the location.

1. Before deciding on architecture/materials, create rich source books for the
   whole requested scope: player-height, overview/top, entering/exiting corridors,
   and close-up landmarks/finishes. Open the actual images, not just their IDs or
   JSON. Use more than one book for a large level, with a shared source identity,
   origin, units, orientation and allocation of the final native-object budget.
   Do not confuse source import size with the output object limit. Add authentic
   version-matched screenshots if the source renders miss materials/models.
   Retry failed captures and record blind spots before large-scale placement.
2. **Before repeating a wall/floor recipe across the level**, compare two or
   three full-size native alternatives for a representative scene in matching
   player cameras. Prefer whole façades and continuous ground, and safe hidden
   overlap/burial when helpful. Judge visible UVs, scale, seams, genuine
   silhouettes, openings and color. Reject mosaic, unwanted grilles and wrong
   materials even if geometry metrics pass. Use visual-pick/cost/edit/match/
   audition or an equivalent real, saved-pair render workflow.
3. Build the remaining zones in visually reviewed iterations; re-open paired
   images and correct actual discrepancies. Use 3D for measurements, coordinates,
   scale, clearance and level connectivity, not as the author of every visible
   patch. Keep the exact earlier/revised pairs.
4. Before calling a high-fidelity remake final, use the opt-in
   `reference visual-preflight` with a declared multi-zone plan and evidence of
   the source coverage, pilot alternatives and distinct rendered revisions.
   `reference visual-review` generates that evidence for any saved pair.
   Separately check functional/navigation constraints. Never claim aesthetic
   or client validation from a successful binary or graph check.
   Incomplete evidence or unacceptable visible discrepancies means draft.
   See [the practical workflow and commands](docs/sectors/VISUAL-WORKFLOW.ru.md).

This is a high-fidelity remake workflow, not a mandatory checklist for an
ordinary original UGC construction, simple edit, or deliberately rough draft.
The author remains free to choose native objects and visual methods.

- Use `pugc init` for a new map and `pugc import` for an existing map.
  Use game XYZ in centimeters, with Z up, and the model's native pivot.
  A positive `yaw_deg` rotates +X toward +Y.
- Find a native `objectId` with `pugc search`. The placement ID identifies
  which instance of a shared model to edit.
- For custom structures, break the design into parts and use
  `pugc --json search --shape X Y Z` to find props across categories.
  See [the map workflow](.agents/skills/pugc-map/SKILL.md) for fitting and assembling them.
- Use scale `[1, 1, 1]` for houses and other buildings with accessible
  interiors so doors, floors, and stairs keep their dimensions.
  `house_scale` flags a deviation. Make a deliberate exception only
  after checking the entrances and interior routes.
- Choose intended ground BEFORE selecting a site. Use `pugc --agent ground-mode PROJECT` and `area --map PROJECT`: native terrain where chosen versus authored surfaces for independent/raised designs. Select floor IDs and/or a Z band for stacked levels. With no map, `area` surveys only the actual island.
- Read `project_sha256` with `pugc --json inspect`. Check the batch with
  `edit --dry-run` before applying it. On `revision_conflict`, inspect
  the changed instances again and prepare a fresh request.
- For a repeatable layout, use the revision from `init`, `import` or
  `inspect` in a `compose` recipe. Use `array` for repeated parts, and
  include position, gap or bounds checks. Preview with `pugc --json
  compose BASE RECIPE`, then publish with `--out MAP.pugc`.
  Discover the request fields with `pugc schema compose` and existing
  placement IDs with `pugc --json inspect BASE --list`.
- Build the map and verify the saved binary. Keep the `.pugc` and
  `.pugc.json` together. Match the measurement and frame by `pugc_sha256`.
- Use native shapes and textures for static maps. The preview includes
  the starting island and water at game Z = 0.
- Use `preview` for final frames and `flythrough` for a camera path
  with keyframes in game centimeters.

[Examples and setup](README.md) · [Scene manifest](docs/SCENE.md)

For named alternatives, seal a common candidate, declare identical cameras
and run `pugc --agent explore … --dir …`. Choose a branch explicitly; use
`resume` and inspect the target before a guarded `revise`. A rejected branch
can be revised but cannot be published. See [the variant workflow](docs/EXPLORE.md).

For a foreign map without a sidecar, use `pugc import MAP.pugc BASE.json
--ignore-receipt` and inspect the generated IDs. For one automatic shared
view, set `"auto_camera":true` in the explore spec and verify its reported
framing coverage before treating the comparison as complete.

For a remake from external geometry, use [the reference workflow](docs/reference-geometry/README.ru.md): import measured, separate game-space reference triangles; check source units/orientation and actual site elevation; inspect openings and sections before fitting native static Props. The saved PUGC may contain only native records. Check multiple fixed views, negative spaces, stock materials, the island and the companion; do not infer client playability.

For a textured remake, follow [the appearance workflow](docs/appearance/README.ru.md). Inspect actual source materials and UV, compare native finishes and their physical scale separately from geometry, then check the entire saved pair in multiple fixed views including the island. Report missing texture evidence and tradeoffs; do not inject source assets or use one color score as proof.
