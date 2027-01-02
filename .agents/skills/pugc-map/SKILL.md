---
name: pugc-map
description: Create, edit, and verify static PUBG UGC maps with the pugc CLI. Use when laying out a map, fitting native props by shape, or assembling original structures from several objects.
---

For external 3D reference authoring, use the manual-only .16 workflow in creator/START.ru.md. Never auto-fill from a source model, NAV, props, masks or catalogue matches. The general procedural compose examples below are for original non-reference projects.

## Original-map brief comes before terrain

Use the [original design studio](../../../creator/ORIGINAL-MAPS.ru.md): different playable ideas, player-height art, select one, then one native slice. For an original project, use `init --ground-mode native-island|independent-ground|above-island` when the design specifies it, otherwise leave undecided. Native island, custom relief and build-above-island are not interchangeable. A physically present stock island does not supply an independent level’s gameplay floor. Do not generate an obligatory island ramp or plateau. Check the independent floor with placement-only measurements; use an explicit, separate terrain survey when you need real-world context.

## Choose what is visible

Consult [the atlas guide](../../../docs/PROP_ATLAS.ru.md). For a named prop, verify its
identity and count with `pugc --agent atlas find "metal barrel" --mode literal --single`.
For a new part, describe the required silhouette, dimensions in cm and exposed material first.
Try `pugc --agent atlas find rod --mode form --blind --size-cm 300 56 56 --sheet beam.png`.
Compare it with `pugc --agent atlas find beam --size-cm 300 56 56`. To expose only part of a model,
try `--face-cm W H --expose-cm 6 --backroom-cm 25`. Reserve `--max-depth-cm` for a hard
limit on the entire model. Review the identity and sides with `atlas show ID --scale X Y Z --sheet check.png`.

Embed parts freely into walls, floors and other props to hide excess geometry and join cleanly.
For a rim try `atlas show 16087 --side +x --expose-cm 6 --backroom-cm 25`. Check the far side,
seams and flicker in player views. Keep deliberate visible or gameplay effects such as new
cover, describe the intent, and check the remaining openings and routes. The full prop still
counts for geometry and budget. An overlap alone needs no repair or special approval.
For reference work choose each pose explicitly. A parallel front anchor accepts `expose_cm`.

# Build and check a map

[Creator card](../../../creator/START.ru.md): choose new map, saved map, external 3D or screenshot. For a textured model, the portable `creator/remake.py` stores the coordinate settings and uses the installed wheel.

1. Use `pugc init` with the selected ground mode or `pugc import` for an existing map. Check the chosen support with `pugc --json area … --map PROJECT` (or explicit surface/IDs), not an obligatory bare terrain survey. Read `data.project_sha256` with
   `pugc --json inspect`. Use game XYZ centimeters for placements.
2. Express the design as parts and measured gaps. For a beam, deck, or
   support, search by the dimensions it needs in the finished assembly.
   Use `pugc --json search --shape 3 .56 .56 --tolerance .2 --limit 8`
   for a 3 m beam. A pillar turned sideways can serve that role.
   Consider repeated, rotated, or combined props across categories.
3. Repeat the search with `--meshes` for candidates in the local pack.
   Add `--scale-range .75 1.5` when that amount of resizing suits the
   design. Use `fit.rotation_xyzw` and any returned `fit.scale` in the
   edit. Use `fit.bounds_cm` for pivot offsets after the transform.
   Inspect the actual surfaces with `asset --obj` or previews when a
   part's silhouette, openings, or contact surfaces matter.
4. Give each part a placement ID and all parts a shared `assembly`.
   Use `array` for repeated placements and `assemblies` with
   `place_assembly` for copies of a multi-part structure. Address the
   parts of a copy as `COPY/PART`. Add checks for the intended result,
   including `clear_volume` with game XYZ corners for an empty passage.
   Preview with `pugc --json compose BASE RECIPE --meshes parts.zip`.
   Use `--details` to trace a generated blocker to its source operation,
   array indices or assembly part.
   For edits to the project itself, use the batch workflow below.
   Use batch `add` for explicit positions and `place_relative` for
   horizontal joins. Use `gap_cm: -20` to inset by 20 cm and `expected_cm: -20`
   in a `gap` check. For oriented faces including floors use `attach` and
   `joint` with `expected_gap_cm`. Run `edit --dry-run` and apply the checked batch.
   If the revision changes, read the project again and recompute affected
   placements.
5. Verify a saved map with `pugc --json verify map.pugc checks.json
   --meshes parts.zip`. Extract the relevant obstacle's `source_ref` to
   a JSON file and resolve any `missing_geometry`. For a PNG pixel, use
   the PNG and its matching index from `preview --out view.png
   --pick-index view.pick`. Save `pugc --json pick view.pick --frame
   view.png --pixel X Y` to a JSON file. Use a placement hit with complete
   coverage, at coordinates from the upper-left of the PNG. Import the referenced map
   and run `pugc --json inspect PROJECT --source-ref FILE`. Use the
   returned placement ID and `data.project_sha256` in a compose recipe
   with one `update`. Include a position check or the original checks.
   Preview, then
   publish with `--out fixed.pugc --expect-pugc-sha256 HASH`, using the
   hash from the successful preview. Verify `fixed.pugc` and match all
   three `pugc_sha256` values. On `revision_conflict`, inspect the
   affected placement again and preview a fresh recipe. Render a new
   indexed PNG from the same camera and repeat the pick to confirm
   what is visible at that pixel after the edit.

Read the [CLI contract](../../../docs/API.md#assemble-from-parts) for the
batch fields and the [map rules](../../../AGENTS.md) for placement
constraints. Run the [gate example](../../../examples/clear_volume/demo.py)
or the [pixel example](../../../examples/pixel_pick/demo.py) to
reproduce these workflows on small meshes.

For alternatives, start with a sealed candidate and run `pugc --agent
explore CANDIDATE variants.json --dir OPTIONS`. Keep cameras shared and
choose explicitly. Resume the selected directory, inspect placement IDs, and
guard the patch with `only`; do not release a rejected alternative. See
`docs/EXPLORE.md` for transfer and publication.
