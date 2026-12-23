# Generate native recipes with trusted local Python

There are two equivalent choices: emit the documented JSON with your own
normal Python code, or import the optional `pugc_toolkit.authoring.Recipe`
helper in a program **you trust and run yourself**. Neither route changes
the requirements for `pugc compose` or `pugc verify`; there is no command,
server hook, AST interpreter or sandbox to execute submitted Python. Do
not run Python from an author you do not trust. Share the emitted JSON
when the recipient should not execute the source.

## Contract

- `Recipe(base_sha256)` binds an ordered request to a base revision.
  `Recipe.from_scene(scene)` reads that identity from a native
  `pugc-scene/1` projection. The ordinary compiler rechecks the actual
  base. The helper does not own placements in the base, regenerate import
  provenance, infer another ID, or change devices/settings.
- `add(id, object_id, at_cm, *, assembly, yaw_deg=None, scale=None)`
  builds one native placement. IDs are chosen by the author and may be
  based on stable section keys; positions are game XYZ in centimetres,
  positive yaw turns +X towards +Y in degrees, and scale is dimensionless.
  No role, unit conversion, snapping or random default is hidden.
- `native(operation)` appends a native operation without translating or
  dropping its fields. Use it for arbitrary native transforms, arrays,
  relative placement, metadata, updates and deletes. Use
  `assembly(name, parts)` and `check(check)` for the native local
  definitions and verification requests. Unsupported operations still fail
  in the normal compiler rather than disappearing.
- `to_json()` returns a deterministic compact schema-1 compose request
  for the same inputs and operation order. It does not search for assets,
  interpret Python, launch a process, open meshes or write files. It
  rejects bad JSON values, non-finite transforms in `add`, duplicate
  directly-created IDs, invalid definitions/checks and over-budget local
  expansion. Authoring bounds: 10,000 operations/checks/definition parts
  per collection, 10,000 generated array/assembly placements total,
  64 JSON levels and 4 MiB of serialized UTF-8. These are data limits,
  not limits on the time, imports, or permissions of the Python process.
  Canonical map validation, revision checks and publication remain in
  the backend. For reproducibility, use explicit parameters, stable
  operation order, pinned input/profile/mesh files, and an explicitly
  initialized local PRNG only if your own generator needs randomness.
  The gallery has no RNG.

## Gallery with 7 or 11 sections

Run the example from the checkout with the Toolkit installed or on
`PYTHONPATH`. Use a local native mesh ZIP. The same source produces the
two sizes, with varying height and width from `i % 3`, including a
+30 cm X offset **only** on the high-Y post in section 2. One build per
size produces 21 and 33 props. The first 21 keys, placements and authored
exception are unchanged.

```sh
pugc --json init base.json --name "Trusted gallery"
pugc --json scene-ir read base.json --out scene.json
python examples/python_authoring/gallery.py scene.json 7 > n7.json
python examples/python_authoring/gallery.py scene.json 11 > n11.json

# Plain stdlib generator; produces exactly the same request bytes.
python examples/python_authoring/gallery.py scene.json 7 --native > n7-plain.json
cmp n7.json n7-plain.json

pugc --json compose base.json n7.json --meshes /path/to/ugc_meshes_all.zip
# Substitute the preview's data.pugc_sha256 in the guarded publication.
pugc --json compose base.json n7.json --meshes /path/to/ugc_meshes_all.zip \
  --out n7.pugc --expect-pugc-sha256 PREVIEW_HASH
jq '{schema: 1, checks}' n7.json > n7-checks.json
pugc --json verify n7.pugc n7-checks.json --meshes /path/to/ugc_meshes_all.zip
```

The checks assert native mesh bounds for every prop and a clear corridor
at walking height. The optional geometry test independently intersects
vertical lines through the posts with the triangles of both native
models. Over both maps it checks 36 post/slab contacts at the highest
actual crown vertices and at most .15 cm of clearance at each centre
(the mesh crown is slightly recessed there), the shared records, identical native/helper files and the preservation of the original
pair on materialization failure. It does not establish in-client collision
behavior.

## Matched local cost

The `gallery` body was **236 o200k_base tokens for both frontends**. When
both frontends already exist, the author writes that source once. If
writing just the measured adapter functions too, the plain adapter is
151 tokens and the helper adapter 61 tokens, a 90-token difference;
common checks, imports and documentation are not counted. These are
public token splits of specified files or I/O, not agent billing.

| Sections | Materialized bytes / tokens, either frontend | Median plain generation / full cycle | Median helper generation / full cycle |
| --- | ---: | ---: | ---: |
| 7 | 6,463 / 2,569 | .028 s / 1.455 s | .084 s / 1.448 s |
| 11 | 10,059 / 3,988 | .033 s / 1.372 s | .139 s / 1.472 s |

Cycle = generator subprocess, native preview, SHA-guarded publish and
independent verify; three repetitions of each size with frontend order
alternated. Shared init and scene staging cost .288 s in this run.
The plain generator could use the known init SHA without the scene
staging step; no extra step is required in its real workflow. Recipe
stdin per cycle (two compose calls) was 5,138 and 7,976 tokens. Native
backend stdout was 9,810 and 14,979 tokens in the first logged cycles for
both modes, not part of the author's source tokens. No model or shell
sandbox was used, so no built-in-function restrictions were triggered
or measured. No rendering was timed. The two paths produced identical
recipes, maps and receipts for the same base.

This fixture shows **no production speed or output-size advantage** from
a new runtime. Use the ready plain Python example as a first-class path.
The optional helper only avoids writing a little surrounding code and adds
local checks; the result does not argue for an evaluator, sandbox,
special-purpose language or mandatory SDK.

```sh
PUGC_TEST_MESHES=/path/to/ugc_meshes_all.zip \
  python -m unittest discover -s tests -p test_python_authoring.py -v
python tests/benchmark_python_authoring.py --meshes /path/to/ugc_meshes_all.zip
```
