# Fit a native prop to a reference part

Fit measures **existing, priced native Props**; it doesn't import meshes or
write a map. Reference vertices are already in game XYZ centimeters (Z up).
Use the real `assets/ugc_meshes_all.zip` after downloading the asset pack, not
the Git LFS pointer. If assets are installed elsewhere, pass that path to
`--meshes`. Install the toolkit's `[geometry]` extra.

```sh
pugc --json reference show gallery.ref.json --limit 8
pugc --json reference fit gallery.ref.json --part r00004 \
  --meshes assets/ugc_meshes_all.zip --query column --limit 4
pugc --json reference fit gallery.ref.json --part r00004 \
  --meshes assets/ugc_meshes_all.zip --ids 12005 12039 12040
```

Use a specific numeric ID, or narrow the search by native name/category/role
(e.g. `column`, `pier`, or `стена concrete`). Terms are combined, not optional.
Material words such as `concrete` filter on slot/asset **name hints**, not
verified material bindings. IDs and query intersect when both are supplied.
The reference's part name and material are only ranking hints when there's no
explicit filter. Without an ID/query filter, eligible Props with a mesh are
screened by complete native bounds, then 28–60 candidates are ranked with
detailed silhouette checks. The report tells you how many were considered and
measured. It isn't an exhaustive fine-grained similarity search.

## Read the candidate and verify the assembly

Each candidate lists its native `objectId`, placement weight, measured
native/fitted dimensions, fit score components, material-slot name evidence,
and a `compose_add` operation. `at_cm` is the **native mesh pivot**, not the
center of the reference. It accounts for the native center offset after scaling
and rotation, including arbitrary reference yaw. Compare `bottom_delta_cm`
before attaching the part to the site or to other props; matching centers does
not promise matching floors or supports.

- `high` and `medium` are geometry-only evidence at this resolution, not a
  confidence in playability, material appearance or orientation of the front.
  If `other_near_tie_yaws_deg` is present and nonempty, check facing in preview.
- `manual_only` is **not** a drop-in proposal. An equal-sized solid wall can
  erase a doorway: inspect the projected gap evidence and break the reference
  into smaller parts around the gap instead. A mechanically compilable
  `compose_add` does not make a poor fit suitable.
- House-category objects (including uncertain/decorative catalog entries) stay
  at `[1, 1, 1]` in fit suggestions. Non-house props can receive modest uniform
  or axis-specific scaling, in native axes and within 0.82–1.22. Native scale is
  favored over a tiny numerical improvement from scaling. There is no
  building-deformation override in this command.
- Only upright poses are tried: four quarter-turns relative to the reference
  part's horizontal orientation. Turned, sloped, or arbitrary pitched shapes
  can still be composed manually, but fit does not infer pitch/roll.

Copy an accepted operation into a `compose` recipe pinned to the base project's
`base_sha256`; rename its placement ID/assembly if needed. Preview and check
the full placement budget, terrain/supports and clearance across every
important opening (not just the individual part). Inspect native-material
renders against the same reference views, then check the saved candidate.
Actual gameplay and collisions still need a PUBG client check.

## What the metrics measure

The fit compares all triangle projections in reference-aligned XY, XZ and YZ
at 49 × 49 pixels per view. Each view uses a shared physical frame for the
candidate and reference. Intersection-over-union (IoU), coverage and spill
describe raster footprints. Gap evidence measures whether the candidate
occupies sizeable empty projected spans between occupied reference pixels; it
does not assert internal void volume, collision, or clearance. For example,
a visible object behind an opening can hide that opening in a projection.
Tiny details, material transparency, and inside/outside surface orientation
cannot be certified by these masks.

High geometry evidence requires mean IoU ≥ .90, worst view ≥ .83, maximum
relative extent error ≤ .12 and projected gap fill ≤ .12. Medium requires
mean IoU ≥ .72, worst view ≥ .60, maximum relative extent error ≤ .32 and
projected gap fill < .35. Relative extent error uses a 20 cm denominator floor
for very thin axes. Low means one or more of the medium thresholds failed.
These are documented heuristic gates, not calibrated probabilities. Candidate
material names never increase the geometric confidence grade.

The archive's complete bounds/material summaries are reusable on disk via the
existing digest-keyed mesh cache. Within one process, repeated queries against
the same archive also reuse the measured masks; batch callers can pass an
already-open game-basis `MeshLibrary`. On one test machine the 698-Prop
uncached full search took 15.49 s and the identical in-process repeat 0.40 s.
The expected runtime varies by pack, shortlist and machine.
