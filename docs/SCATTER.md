# Deterministic scatter of named static assemblies

Install the optional geometry dependencies with
`pip install 'pubg-ugc-toolkit[scatter]'`. Use a local native mesh ZIP
and, for terrain support, the pinned island GLB supplied by
`--base-level` or the existing verified local cache.

```json
{
  "op": "scatter", "id": "grove", "assembly": "plant",
  "polygon_cm": [[38500,49700],[40700,49700],[40700,51900],[38500,51900]],
  "count": 12, "seed": 37, "min_distance_cm": 250, "support": "terrain",
  "yaw_range_deg": [0,360],
  "exclude": [{"bounds_cm":[38500,50850,40700,51150]}],
  "max_attempts": 512
}
```

Place this operation in an ordinary compose recipe with a named
`assemblies.plant` definition. It uses the existing assembly part format
and emits normal static props with IDs such as `grove-2/foot` and
`grove-2/canopy`. Any input can explicitly request `water` support, with
the same rigid policy at game Z=0. Use a single `yaw_deg` (default 0) for
a uniform orientation, or a finite ordered `yaw_range_deg` to sample it
independently of X/Y within the same versioned candidate stream.

For a sparser rhythm set `count` to 5, leaving seed and spacing unchanged.
For a wider break, enlarge the exclusion strip, not the minimum pivot
distance: these are different tests. The example strip is 300 cm wide.
A native amendment such as
`{"op":"update","id":"grove-2/canopy","fields":{"at_cm":[39500,50300,1175]}}`
changes only that declared ID after expansion; read its actual current
pose first and use explicit checks to validate the resulting design.
An explicit post-expansion edit is not constrained by the initial
scatter proposal policy.

## Geometry and evidence

- `pugc-scatter/1` derives three 53-bit fractions from a standard SHA-256
  digest keyed by version, integer seed, operation ID, zero-based slot
  and local attempt. X/Y come from the polygon envelope; yaw uses the
  third fraction if a range is supplied. No expression, global RNG or
  sort-order-dependent numbering is used. Different groups are independent,
  including in the collision policy; use ordinary cross-group checks if
  groups can interfere.
- All transformed mesh triangles are projected onto XY, including their
  edge or point projections. A concave polygon must cover the resulting
  full projection; any intersection with an exclusion box rejects the
  pose. The pivot alone cannot hide an overhang. Polygon boundary touch
  is allowed; touching an exclusion boundary is rejected.
- Minimum center separation is evaluated independently of copy collision.
  Between accepted copies, a conservative per-part test rejects
  intersecting full projections if their translated vertical intervals
  also touch or overlap. Disjoint prisms prove distinct static geometry;
  intersecting prisms may conservatively reject geometry that a general
  3D triangle collision solver could separate. The operation does not
  promise player collision behavior or clearance against arbitrary other
  objects in the map.
- Terrain support intersects each projected mesh triangle with overlapping
  verified terrain triangles. The greatest height difference is attained
  at an overlap vertex or segment endpoint; one scalar Z shift applies to
  every part. This seats the lowest available surfaces while preserving
  all internal offsets. Terrain must cover the full projection so missing
  terrain is never treated as empty mesh. Steep slopes can leave some
  parts suspended; this is rigid seating, not deformation or terrain
  flattening.
- There are at most 128 copies and 4,096 trials per scatter, and at most
  8,192 reserved trials across the whole recipe. The default reserves
  4,096 per operation, so use an explicit smaller `max_attempts` for more
  independent groups. A scatter definition uses at most 128 parts and
  24,000 mesh triangles; terrain processing additionally caps the local
  terrain faces and intersection work. The existing shared 10,000-part
  expansion and profile budgets remain in force. Exhaustion never
  publishes a partial result. It reports requested/placed counts, bounded
  trials, rejection reasons and representative failed poses. Missing
  coverage or missing required geometry is a resource error.
- A sealed compose candidate records native expanded IDs and their source
  operation, slot, part, algorithm version, seed, attempt, and copy pose.
  The resource hashes are frozen with the candidate. `--details` shows
  compact scatter provenance, and a later blocking check can retain the
  responsible part's origin.

## Verify the corridor independently

For the 300 cm example, use a normal `clear_volume` covering the strip
above the ground and a `walkable_route` along its centerline at the
verified walking elevation. Save the checks as schema 1 JSON and run
`pugc --agent verify MAP.pugc CHECKS.json --meshes ZIP --base-level GLB`
on the saved pair. Do not infer route coverage from the scatter operation
itself. A deliberately inserted box should separately fail both checks
while leaving the independent scatter placements identical.

The tests cover a concave footprint, rotated overhangs, rigid seating at
a terrain peak between mesh vertices, positive/negative decoded routes
on the real island, limits, missing resources, a preserved existing pair
after exhausted packing, isolated seed changes, and a direct local edit.

```sh
PUGC_TEST_ISLAND=/path/to/mod_main_level.glb \
  python -m unittest discover -s tests -p test_scatter_layout.py -v
```
