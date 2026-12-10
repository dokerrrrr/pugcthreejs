---
name: pugc-map
description: Create, edit, and verify static PUBG UGC maps with the pugc CLI. Use when laying out a map, fitting native props by shape, or assembling original structures from several objects.
---

# Build and check a map

1. Start with `pugc init` or `pugc import`. Inspect the site with
   `pugc --json area` and read `data.project_sha256` with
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
   For repeated structures, use a `compose` recipe with an `array`
   operation. Set counts and game XYZ step vectors, and add a `position`,
   `gap` or `bounds` check for the intended result. Preview with
   `pugc --json compose BASE RECIPE`, then publish with `--out MAP.pugc`.
   For edits to the project itself, use the batch workflow below.
   Use batch `add` for explicit positions and `place_relative` for
   horizontal joins. Run `edit --dry-run` and apply the checked batch.
   If the revision changes, read the project again and recompute affected
   placements.
5. Build the `.pugc`. Record the requested gaps and assembly bounds in
   a [checks file](../../../docs/API.md#verify-a-saved-map) and run
   `pugc --json verify map.pugc checks.json --meshes parts.zip`.
   Use `validate` for a format check alone and `preview` to inspect
   joints and usable surfaces. Match reports and frames by `pugc_sha256`.

Read the [CLI contract](../../../docs/API.md#assemble-from-parts) for the
batch fields and the [map rules](../../../AGENTS.md) for placement
constraints.
