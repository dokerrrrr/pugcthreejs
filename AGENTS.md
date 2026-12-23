# Working with PUBG UGC maps

**Explicit requests required:** Do not add gameplay devices or configure map settings unless the user explicitly requests that specific action. A general request to create, edit, or improve a map does not authorize either action. Preserve existing devices and map settings unless the user explicitly asks to change them.

**Map author, not toolkit developer?** Start with [the short creator card](creator/START.ru.md). A textured remake can use the portable `creator/remake.py` with the installed wheel. Keep developer reviews and past solved challenges out of a new author’s prompt.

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
- Inspect the site with `pugc --json area` before placing objects.
  For a road, deck, or other placed surface, provide `--map`, `--meshes`,
  and the appropriate `--ids` or `--z-range-cm`.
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
