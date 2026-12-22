# Native geometry: candidate, pivot, support and corridor

Use the same local mesh ZIP through search, measurement and publication. A
catalog hit or an AABB is not evidence that a part is supported, a corridor is
empty, or a roof covers a route.

```sh
pugc --json search --shape 0.55 0.55 2.95 --tolerance 0.15 \
  --meshes "$MESHES" --limit 3 --compact
pugc --json area 39600 50600 40400 51400 --base-level "$ISLAND" --offline
pugc --json fit 12005 --meshes "$MESHES" --base-level "$ISLAND" --offline \
  --at-xy-cm 40000 51000 --yaw-deg 37 --scale .65 .9 1.23
```

- Shape dimensions and fit errors are in metres; signed native and oriented
  bounds are in game XYZ centimetres relative to the model's own origin.
  Shape uses right-angle rotations and reports its matching tolerance,
  candidate counts and mesh ZIP SHA-256. A reduced pack covers only part of the
  catalog. Catalog-only hits can provide dimensions, not a known native pivot or
  a publishable clearance. The fit row reports its own coverage separately.
- `area` reports complete/partial/none coverage, the island and/or mesh
  SHA-256 and its method. `--grid` reveals discrete samples. An extrema
  report from a sample grid is not a continuous coverage proof.
- `fit` without XY shows transformed bounds; with XY it samples terrain at
  the lowest transformed vertices (within 0.02 cm). It reports the minimum
  non-penetrating pivot Z across those probes and the largest residual lift.
  It preserves XY, yaw and scale, writes no map, and returns a finding if
  the lift exceeds the declared tolerance. A missing mesh means unknown pivot
  and exit 4, not an estimate. Use `--expect-mesh-sha256 SHA` to lock the
  archive to a prior measurement. At the terrace in the example, pillar 12005
  needs pivot Z about **1193.20865**, not ground Z **1058.59375**.

## Requirements for published assets

`compose` and `verify` run the same checks on decoded saved records. Include
`mesh_sha256` in `rests_on`, `overhead`, or `clear_volume` to require a
specific snapshot; a stale archive returns exit 4. The existing
`footprint_support` (terrain), `walkable_route` and strict interior
`clear_volume` algorithms are unchanged. A triangle entering the corridor
near its edge blocks it; simple boundary contact is allowed. Missing geometry
never proves that a corridor is clear.

```json
{"schema":1,"checks":[
  {"id":"seated","type":"rests_on","instance":"bench","on":["pier"],"tolerance_cm":1},
  {"id":"shelter","type":"overhead","ids":["roof-0","roof-1","roof-2","roof-3","roof-4"],
   "points_cm":[[57440,51000,123],[58560,51000,123]],"width_cm":100,"step_cm":50,
   "height_range_cm":[180,500],"min_fraction":0.95}
]}
```

- **rests_on** tests the lowest vertex contacts (or explicit
  `contact_points_cm` in the tested part's unscaled native XYZ) against the
  highest admissible upward-facing triangle at the same XY. Faces over 45°
  from horizontal are excluded. Set `surface_z_range_cm` to limit a layered
  support in absolute game Z; `max_surface_delta_cm` limits how far above the
  contact the search may consider a surface (default max of 5 cm and the
  requested tolerance). Positive gap means lift; negative gap means penetration.
  The summary names the worst probe and support, reports both extremes and
  missing probes, and suggests a vertical displacement only when all probes
  hit and a single displacement can work.
- **overhead** samples the center and both edges across route stations.
  Triangle intersections are restricted to the given height band **above the
  route at each sample**. Duplicate hits at one probe count once. The result
  gives coverage fraction, first miss and longest sampled run of stations with
  a miss. `walkable_route` still checks freedom beneath the roof.
- Add `"details":true` to retain contact/roof probes with surface IDs in the
  result. Missing expected IDs are explicit failures (exit 2). Missing,
  unreadable or stale native geometry produces `unavailable` (exit 4).
  These are render mesh checks, not physical stability, continuous roofing, or
  PUBG client collision guarantees.

## Reproduce the native check

Use local LFS originals and the toolkit's geometry extra:

```sh
pugc fetch-pack small --archive "$ASSETS/ugc_meshes_all.zip" --out "$WORK/route-meshes.zip"
python -B examples/native_support/check.py --meshes "$WORK/route-meshes.zip" \
  --base-level "$ASSETS/mod_main_level.glb"
python -B -m unittest discover -s tests -p test_mesh_contact.py
```

The script recreates the public [#27 shore fixture](https://github.com/dokerrrrr/pugcthreejs/issues/27)
without rendering. It checks A/B/C/B2 through staged compose and standalone
verify, rejects missing/displaced roofs and lifted/off-deck benches, and
matches B's independent five measured roof heights. It also fits three native
types at separate flat-terrain positions and compares saved native bounds
with independently recorded offsets and terrain elevation. Synthetic tests
cover a displaced origin, yaw/nonuniform scale, empty frame center, unsupported
foot, step, overhead overhang, rotated support, edge blocker, wrong snapshot and
missing mesh. No part is moved automatically.
