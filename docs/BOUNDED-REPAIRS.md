# Bounded blocker repairs

If the desired move is already known, use an ordinary [candidate
patch](CANDIDATES.md). A request to move a part by exactly 75 cm does not
need search, and the engine never silently changes that requested distance.
Use search when the desired distance is not yet known.

```json
{"schema":1,"check":"gate-center","move":["blocker"],"axes":["+Y","-Y"],"max_cm":200,"step_cm":10,"limit":2}
```

```sh
pugc --agent revise work/blocked moves.json --suggest work/choices
# Only after the author chooses the positive variant:
pugc --agent revise work/blocked work/choices/plus-y.json --save-candidate work/fixed
pugc --agent publish work/fixed --out published.pugc
pugc --agent verify published.pugc work/fixed/checks.json --meshes parts.zip
```

The choice directory must not exist (its parent must exist), and may not
be inside the parent candidate. Search writes patch JSON files and a
`report.json`, not a candidate, a visual render, or a published map. It
leaves the source candidate and any previously published pair unchanged.
`--save-candidate` is intentionally a separate call.

## Scope and guarantees

- One named currently blocking **static** placement and one inherited
  `clear_volume` check, with distinct directions from `+X,-X,+Y,-Y`.
  Distances are positive integral centimetres and are sampled in increasing
  multiples of `step_cm` through `max_cm` inclusive. The range is not
  extended to hit a boundary between grid points. Moving a whole section
  together is not part of this version.
- The grid must contain at most 600 points before geometry is opened.
  At each point the existing clear-volume geometry check uses the rotated
  AABB as a broad phase against the allowed box, and then exact mesh
  triangles/winding as needed. AABB overlap is **not** proof that a move
  fails, and no binary search or monotone-behavior assumption is used.
- Only a point locally clear of the requested volume advances to ordinary
  compose and verification of the **decoded** map with every inherited
  constraint. Other checks can veto an apparently clear direction, including
  another protected volume. No allowance to alter tolerances, exclude an
  obstacle, delete another placement, or move a protected record is inferred.
  The full candidate diff must change only the selected placement.
- Up to 64 full compilations are permitted. The response reports the number
  of exact local probes and full checks separately. When this cap stops the
  search, `complete: false` means no global minimum is asserted. With
  `complete: true`, each returned move is the nearest verified grid point
  in its direction, or all permitted points were rejected. Choices are
  sorted by distance followed by the input axis order, then limited to the
  requested number of results. The detailed report contains rejections
  and retained warnings; elapsed time covers search and verification,
  not writing the choices directory.
- Each proposal is a normal native `update` patch extended with an exact
  guard on the parent candidate, inherited checks, original pose, axis,
  tested distance/range, allowed ID and verified candidate map hash. A
  stale or changed selection does not create a candidate. Applying it
  still repeats normal verification. This is a local consistency guard,
  not an authentication signature.
- Exit 2 means no verified option under these rules (check `complete`
  before treating this as exhaustive). Exit 4 means missing or incomplete
  geometry, **not** that no repair exists. Supply the same frozen resource
  at another path with `--meshes` if it was moved. If the parent itself
  never had coverage, compose a new parent with the complete mesh archive
  or required island asset before searching.

## Gate evidence

With the native-format box fixture, each two-sided move of 150 cm reaches
the boundary without entering it. The 200 cm / 10 cm grid returned +150
and −150 after **30 local probes and 2 full builds**. At 149 cm maximum
and 1 cm step, **298 local probes, 0 full builds** found no solution.
An inherited volume on the +Y side eliminated the positive move. An
asymmetric single-sided open mesh in a generated assembly had different
nearest solutions, −125 and +150 cm. These checks concern static render
geometry, not in-client PUBG collision or appearance.

The single successful suggestion response was **134 visible
o200k_base tokens** from the offline-installed wheel with the guarded release
command, under the 350-token target. The displayed search elapsed time was
.131 s. Including the chosen revise, publish and independent verify:

| Path after the common rejected parent | CLI calls | Input / output tokens | Wall time |
| --- | ---: | ---: | ---: |
| Known specific move | 3 | 39 / 667 | .682 s |
| One bounded search, author selects | 4 | 39 / 801 | .929 s |
| Repeated full compose grid checks | 33 | 7,689 / 11,226 | 7.556 s |

For reproducibility:

```sh
python -m unittest discover -s tests -p test_bounded_repairs.py -v
python tests/benchmark_bounded_repairs.py --publish
```

The comparative benchmark keeps the rejected parent/setup common. “Known”
submits the already-known update directly; “bounded” submits one search
and chooses the positive file; “repeated compose” individually checks the
same grid points with full compose until one passes per direction. The
last is a simple verifiable baseline, not the fastest possible human or
model workflow. Commands, reasoning, and publication setup are not model
billing. Byte identities of the repaired map and receipt are compared
across all three paths.
