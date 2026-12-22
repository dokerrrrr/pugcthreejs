# Native attachments, spans and saved-map joints

Use `pugc schema compose`, `pugc schema verify` and `pugc capabilities` to
discover `attach`, `span` and `joint`. These use the same local native
mesh ZIP as [geometry search and fit](NATIVE_GEOMETRY.md). Optional
`mesh_sha256` binds each operation or check to that archive.

## Attach a top plate

Add this operation after placing `gate-a` (the existing synthetic gate
fixture has a 100×100×200 cm pillar at [50000,51000,1200]):

```json
{"op":"attach","id":"cap","to":{"id":"gate-a","face":"+Z"},"from":{"face":"-Z"},
 "fields":{"objectId":12005,"scale":[2,2,0.25],"assembly":"Gate"},"gap_cm":0}
```

`face` selects the center of one local native **bounding-box face**, not
the center of a visible triangle or a physics contact. The six signed axes
are evaluated before scale, rotation and translation. Alternatively select
an exact `point_cm` in unscaled native XYZ and optionally give a local
`normal`. The transform is **translation + rotation × (scale × point)**.
Normals use the normalized inverse transpose of the same linear transform.
Supply a rotation in `fields` so two given normals oppose; the default
angular tolerance is 0.5°. There is no automatic twist. The optional
`offset_cm` is in the target's unscaled local axes. Signed `gap_cm` is
applied along its **world** normal. Omit `at_cm`: the solver computes the
new pivot and cannot target a nonexistent, later or same instance.

A named assembly part can have `{"id":"cap","fields":{...},"attach":{...}}`
instead of `fields.at_cm`. Its `attach` contains the operation above
without top-level `op`, `id`, or `fields`; the target is an earlier local
part. On copying, normal and offset follow the target, explicit child
orientation receives the copy yaw once, and IDs stay `COPY/PART`.

## Check the saved map

```json
{"id":"cap-seam","type":"joint","a":{"id":"gate-a","face":"+Z"},
 "b":{"id":"cap","face":"-Z"},"expected_gap_cm":0,"tolerance_cm":0.1}
```

This reports world anchors, the signed normal gap (a negative gap places B
on the inside of A's reference plane), in-plane error, angle error and a
suggested **translation delta** for B, not an automatic repair. If an
intentional offset is declared, the required signed gap is relative to
that offset and both raw and adjusted values are reported. Without a
normal on A the check uses point separation and requires zero expected gap.
The map is verified by the same code before `compose --out` and after
publication with `verify`. A missing mesh or stale archive stays
`unavailable` (exit 4). An absent expected instance or violated check is a
finding (exit 2).

Optional `surface_check_cm` asks whether both reference locations are
actually within that distance of their respective **world mesh triangles**.
It catches, for example, the hollow center of a ring whose box face center
would otherwise match. This is only a local triangle witness; it does not
establish continuous contact, non-penetration everywhere, structural
stability or client collision. Use `rests_on`/clearance checks for those
separate geometric claims. `client_collision` is always `"unknown"`.

## Fit a horizontal span

```json
{"op":"span","id":"lintel","fields":{"objectId":12005,"assembly":"Gate","scale":[1,1,0.25]},
 "to":[{"id":"gate-a","face":"+Z"},{"id":"gate-b","face":"+Z"}],
 "from":[{"point_cm":[-50,0,0]},{"point_cm":[50,0,0]}],
 "stretch":{"axis":"X","range":[1,8]},"tolerance_cm":0.1}
```

Span uses two ordered targets with distinct IDs, keeps +Z up, chooses yaw
and changes only the declared local X or Y scale. Both local endpoints
must differ along that axis only. No user-supplied yaw is accepted. Both
end errors are verified after scale quantization to the placement profile.
Use two `joint` checks in the recipe to verify those ends later. At 700 cm,
the example gives pivot [50350,51000,1400] and scale [7,1,0.25]. A maximum
scale of 6.8 declines with a **+20 cm** length residual. Editing a support
earlier in a recipe recalculates the span; editing it later leaves the
existing lintel unchanged and the joint check can show the break.

Run `python -B -m unittest discover -s tests -p test_native_joints.py`.
The box controls cover an exact explicit-add equivalent, signed ±2 cm gap
and repair, all six faces, off-center pivots under 37°/90° yaw and
nonuniform scale, one rotated assembly, local witnesses, unavailable
meshes, and span quantization/order. The separate `fit_ref` palette API,
automated twist, non-horizontal spans, visual anchor overlays and
client acceptance are not part of this implementation.
