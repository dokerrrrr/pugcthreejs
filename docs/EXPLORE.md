# Compare independent variants and continue one

Start with one [sealed compose candidate](CANDIDATES.md), even if a configured
check reports a fixable discrepancy. Prepare a schema-1 spec (`pugc schema explore`):

```json
{"schema":1,"variants":[
  {"id":"A","patch":"flat.json","intent":"Flat roof"},
  {"id":"B","patch":"steps.json","intent":"Five sections stepping up to the center"},
  {"id":"C","patch":"wings.json","intent":"Two tilted wings"}
],"cameras":["entry.json","view.json"],"size":[640,360],"protect":["pier","accent0"]}
```

Each patch uses the ordinary `revise` format: guarded replacements or
appended operations, and optionally `only` for strict editing scope. The
same parent, resource hashes and mandatory checks are inherited separately
by every branch. The variants file's directory anchors patch and camera paths.
Use one to three explicit shared poses for rendering, or set
`"auto_camera":true` instead of `cameras`. Explicit cameras can also be
inline `{"id":"entry","pose":{...}}` objects. Eye/target, FOV or orthographic
height, roll and clip planes are shared; so are resolution and the renderer's
presentation style. There is no per-variant camera or light optimization.

```sh
pugc --agent explore work/common variants.json --dir work/options
# Optional comparison, with a real local Chromium executable:
pugc --agent explore work/common variants.json --dir work/rendered \
  --render --chromium "$CHROMIUM"
```

The command creates a **new** directory. `comparison.json` contains the
variant status, exact candidate/map/receipt hashes, required checks, budget,
number of placements, number of distinct models, changed IDs, and links to
the complete candidate reports. An accepted row passed its configured
native checks; if none were configured this does not prove any geometry
condition. A valid PUGC with failing checks is a sealed **rejected**
candidate, retained for revision, not a map ready to publish. An invalid patch
is reported separately and may have no candidate directory at all. None of
these outcomes blocks another valid sibling. If no candidate passed, the exit
status reports rejection or unavailability. No winner is chosen automatically.

With `--render`, map-bound PNGs, pick indexes and camera reports go into
`evidence/VARIANT/`, **outside** the sealed candidates. The PNG overview
shows variants in columns and shared cameras in rows. Only views bound to the
correct map and pinned geometry, with complete render geometry and the
requested camera, receive a complete visual status. The separate center-pixel
pick is one observation, not a full visibility threshold. Without a renderer,
scene coverage, or frozen mesh archive, the visual result is unavailable or
not checked. Native statuses still stand. This pass uses untextured render
geometry, not client collision, load, or material acceptance.

## One automatic camera for the comparison

With `"auto_camera":true`, first build the decoded variants (including
diagnostic candidates that still have a native pair). Inspect actual
transformed mesh vertices, not pivot coordinates or catalog size estimates.
Fit **one** orthographic isometric pose to their union in game centimetres.
Every render uses that fixed pose; each published variant directory seals the
same numeric pose in `context.json`. No branch gets individual zoom.

By default the scan uses the common candidate's pinned native mesh ZIP. If
that candidate had no native mesh dependency, pass an explicit local
`--camera-meshes FILE` for this check and render only. Its hash is recorded
separately from native publication resources. With `--render` the same hash
must appear in the rendering receipt. Neither this flag nor a camera can
upgrade the required checks used for publication.

`comparison.json` reports `framing.coverage` and per-variant real bounds,
including IDs whose geometry could not be measured. A partial union uses
only actual visible-geometry samples and is not proof that unseen geometry
fits. If no usable geometry is measured, no pose or overview is invented;
valid native candidates still survive and requested visual evidence is
reported as unavailable. The island is context, not an object that expands
the union. Without `--render` an automatic pose can be computed but no
visual claim is made.

## Resume on another folder or computer

```sh
pugc --agent resume work/options/B
pugc --agent inspect work/options/B/project.json --id bench
pugc --agent revise work/options/B move.json --save-candidate work/B2
pugc --json publish work/B2 --out gallery.pugc --base separately-kept-base.json
pugc --json verify gallery.pugc work/B2/checks.json --meshes "$MESHES" --base-level "$ISLAND"
```

The variant directory is independently portable: it contains the authoring
base bytes, recipe, materialized project, checks, report and sealed
`context.json` (intent, fixed camera poses and protected IDs). It does not
need the original named patch, its camera files, or neighboring variants to
resume. Use byte-identical moved resources via `--meshes`, `--base-level`
or `--profile` on revision and release. Final publication still requires an
**independent** base matching the original bytes; the copy inside the
candidate is not proof that the authoring base was left unchanged. For a
foreign native map without a companion receipt, use
`pugc import foreign.pugc base.json --ignore-receipt`, then inspect the actual
imported IDs before composing. Choose an explicit candidate hash at release.

In the shore fixture, inspect returns bench Y=51,120 cm. The pinned release
base can use the ordinary absolute native operation:

```json
{"schema":1,"only":["bench"],"append":[
  {"op":"update","id":"bench","fields":{"at_cm":[58000,51195,123.05547]}}
]}
```

`only` prevents changing any other placement; the sealed `protect` list
also blocks changing shoreline pieces even if a later patch does not declare
`only`. Compare the old and new candidate checks before publishing.

## Reproduce the shoreline acceptance

```sh
pugc fetch-pack small --archive "$ASSETS/ugc_meshes_all.zip" --out "$WORK/route-meshes.zip"
python -B examples/explore_gallery/run.py --work "$WORK/shore-explore" \
  --meshes "$WORK/route-meshes.zip" --base-level "$ASSETS/mod_main_level.glb" \
  --chromium "$CHROMIUM"
```

Leave out `--chromium` for the native-only workflow, which does not require
WebGL. The script moves the original authoring folder aside before the second
session, copies only the selected candidate and the byte-identical resources
plus the separate release base, inspects the bench, applies +75 cm, and tests
a forbidden movement. It does not ask an AI to choose B and contains no
authoring research or aesthetic preference rating. `fixture-report.json`
separates setup, command wall time, native outcome and client status.
`fixture-traces.json` retains the exact text used to measure command
stdin/stdout; image reading, model reasoning and setup are not model usage.

Rendered material comparisons, the visual coverage threshold work, cross-agent creative evaluation, and PUBG PC
acceptance are outside this fixture. The scope of the release base does not
imply that later role palette, relative selectors, support or roofing checks
are integrated.

### Observed deterministic run

The native-only and Chromium 151 runs used the same stamped synthetic base,
the genuine nine-mesh pack and the native island GLB. They independently
produced the **same B2 map and receipt bytes** (map SHA
`fc0f8f5cc3789e07ce8b9fd0dbacce99f883abe417c70c9b45fdd20a783f1a02`).

| Variant | Placements | Native verdict | Entry center, fixed camera |
| --- | ---: | --- | --- |
| A, flat roof | 26 | accepted | `accent0` |
| B, five stepped sections | 30 | accepted | `accent0` |
| C, sloped wings | 27 | accepted | `accent0` |
| D, kept blocker | 27 | rejected | obstruction remains visible |

All four branches had two bound views in the rendered run. The script
explicitly selected B, removed the original path by relocation, and released
B2 only after the independent base and required checks were confirmed.
The materialized project and receipt comparison showed only bench Y
51,120 → 51,195 cm (and the new map hash), with all original candidates
unchanged. The reverse edit restored both original B files byte-for-byte.
Both fresh B2 frames bind the published PUGC and candidate SHA; the B2
entry center also hit `accent0`. The selected release reports
`awaiting_pubg_pc`, **not** a client pass.

| Stage | Wall seconds in observed run | Visible stdin/stdout, public o200k proxy |
| --- | ---: | ---: |
| Shared scripted setup and diagnostic parent (rendered run) | 12.47 | not measured as authorship |
| Explore without a renderer | 1.81 | separate native-only run |
| Explore with eight Chromium views | 21.56 | 0 / 303 |
| Resume relocated B | 0.16 | 0 / 363 |
| Inspect bench only | 0.17 | 0 / 261 |
| Submit guarded +75 cm revision | 1.35 | 50 / 219 |
| Recompile and publish B2 | 1.50 | 0 / 295 |
| Standalone full JSON verify of B2 | 1.06 | 0 / 4,227 |

These were two local fixture processes, not a throughput benchmark or
a model test. The 1,017-byte generated spec and 15,751 bytes of generated
patch files were passed by pathname, so the explore command's empty stdin
does not mean there was no input. Command-line arguments, file reads, model
reasoning and image interpretation were not counted. The two B2 renders
took about 2.41 and 2.50 seconds separately. No exact billing or artistic
preference conclusion follows from these measurements.
