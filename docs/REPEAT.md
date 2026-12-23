# Repeat a static assembly along a ring or path

`pugc compose` accepts a named `repeat` alongside ordinary `array` and `place_assembly`.
The pose of each station is lowered to the existing native assembly copy. Part order and metadata
are unchanged. A zero-based original slot plus the local part name is a stable address, e.g.
`arc-7/cap`. An update to a skipped slot is an error; the next slot does not inherit it.

```json
{"op":"repeat","id":"arc","assembly":"frame","ring":{"center_cm":[50000,51000,1200],"radius_cm":1800,"count":24},"align":"tangent"}
```

- Full 360° sweeps omit the duplicate endpoint; partial sweeps include both ends.
  Negative sweep reverses tangency. A single copy is at the start. `fixed`, `inward`,
  `outward`, and `tangent` orient local +X; an optional extra yaw is applied once.
- A path uses `"path":{"points_cm":[[50000,51000,900],[50500,51000,900],[50500,51400,930]],"step_cm":200}`.
  Distance is cumulative XY; Z is interpolated between the control vertices. At a corner use the outgoing
  segment; at the end use the last segment. Keep only the last complete step, never an extra short one.
  A positive `lateral_cm` offsets to the left of this tangent (negative = right). On an exact corner
  this is an outgoing normal, **not** a mitered parallel curve. Each offset must be at most half the
  shortest segment; a nonzero lateral offset on a 180° reversal is refused.
- `"skip":[3,8]` opens gates without renumbering. `"variants":["open","canopy"]` cycles named
  assembly definitions by original slot, including skipped slots. To move the entrance, change only
  the list of skipped slots; updates remain keyed to exact slot/part. A denser path uses a smaller step;
  changing step changes the world position of the same ordinal, so always review the affected set in a
  guarded revision instead of treating an index as a permanent physical location.
- `"profile":{"part":"cap","field":"offset_z_cm","keys":[[0,0],[2,140],[4,0]]}` adds
  0, 70, 140, 70 and 0 cm to that part of a five-station repeat before skips or later hand edits.
  Changing 140 to 100 gives 0, 50, 100, 50 and 0. Keys must be strictly increasing and cover both
  endpoints. Every variant must contain the part. This changes the cap height, **not** the height
  of its supports; check connections/clearance separately.
- Per request: at most 10,000 original candidate stations (skipped slots still count), and at most
  10,000 expanded parts shared with other generated operations. Profile placement budgets still apply.
  Invalid or oversized requests never replace an existing published pair.
- For an independent check, export the *unshifted* path axis with explicit actual walking-surface Z:
  `pugc --json repeat-route recipe.json --id lane --surface-z-cm 100 100 110 --width-cm 90 --height-cm 180 --max-step-cm 12 --out corridor.json`.
  Then `pugc --json verify map.pugc corridor.json --meshes parts.zip`. One Z value may be repeated over
  the route; otherwise supply one per control vertex. Never infer a floor from the assembly pivot.
  The output is a new verification file, not a passed route. In compose, `--details` links a blocked
  volume to the source slot, part, angle or distance. Use native full-geometry checks where appropriate.

**Measured boundary.** On the isolated installed wheel, the numerical 24×3 control and two deterministic
runs wrote identical maps **and** sidecars; all 72 IDs and their order matched 24 independently generated
explicit copies. Only `arc-7/cap` changed after a hand edit. Full minified input including all three
local parts: 464 bytes / 178 o200k tokens vs 3,097 bytes / 1,121 tokens. This is a comparison of payload
size, **not** author billing; prepared Python is a legitimate alternative. A separate synthetic mesh
fixture verified a 90-cm aisle between two lanes on a saved map. Blocking it reported three exact slots
and left the earlier map untouched. No live-client or artistic rating is implied.

This feature is the deterministic part of issue #25. Irregular terrain-aware scatter, automatic
vertical supports and cross-revision reinterpretation of indices are separate concerns.
