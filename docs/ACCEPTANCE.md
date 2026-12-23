# Acceptance

## Pixel picking and targeted repair for issue #12

Run the example with a rendering installation and a base-only installation
of the same wheel. It generates a small mesh ZIP and builds both inputs
from the same PUGC bytes.

```sh
checkout="$PWD"
run_dir="$(mktemp -d)"
python -m pip wheel --no-deps . -w "$run_dir/wheel"
python -m venv "$run_dir/render"
python -m venv "$run_dir/base"
wheel="$(find "$run_dir/wheel" -name '*.whl' -print -quit)"
"$run_dir/render/bin/pip" install "$wheel[render]"
"$run_dir/render/bin/python" -m playwright install chromium
"$run_dir/base/bin/pip" install "$wheel"
cd "$run_dir"
"$run_dir/render/bin/python" "$checkout/examples/pixel_pick/demo.py" --work frames \
  --pugc "$run_dir/render/bin/pugc" --base-pugc "$run_dir/base/bin/pugc"
```

The 192 × 108 PNG starts with record 1 visible at pixel `[96, 54]` and
background at `[4, 4]`. The pick and the volume check identify the same
source record. Inspect returns `front` with the receipt and `import-0001`
without it. Compose moves that placement to `[50300, 51100, 1200]` cm.
The decoded binary retains record order, device data, events, and
settings. Independent `verify` matches the compose preview and published
hash and confirms the new position. Rendering the same camera again
shows record 0 at `[96, 54]`. CPU rays through the centres of the two
queried pixels corroborate the visible records and the background.

Measured with headless Chromium 158 and the installed wheel. Hit sizes
include the full CLI JSON envelope. Each workflow uses one colour render
for the initial frame and serves ten queries from that pair using the
base-only wheel. Those queries launch Chromium zero times.

| Source | Colour renders (before + after) | Placement edits | Index bytes (before / after) | Hit JSON bytes (before / after) |
| --- | ---: | ---: | ---: | ---: |
| With receipt | 2 | 1 | 501 / 499 | 318 / 317 |
| Binary only | 2 | 1 | 522 / 520 | 323 / 323 |

The Chromium CI job also tests a rotated camera, an orthographic camera
with near-plane clipping, an alpha-tested texture hole, terrain and
water, a missing mesh, and PNGs swapped between cameras. The base tests
simulate interruption between writes with identical PNG pixels but
different indexed surfaces and assert the frame hash mismatch.

[Before PNG](acceptance/pixel-pick/before.png) · [Before hit](acceptance/pixel-pick/before.hit.json) ·
[After PNG](acceptance/pixel-pick/after.png) · [After hit](acceptance/pixel-pick/after.hit.json)

## Gate clearance and reusable frames for issue #10

Build a wheel from the checkout and run the example in an empty working
directory. The example writes the native-format test ZIP, the ready
requests `empty.json`, `blocked.json`, `checks.json` and `repair.json`,
and the verification replies. It runs every edit, build and verification
through the installed CLI.

```sh
checkout="$PWD"
run_dir="$(mktemp -d)"
python -m pip wheel --no-deps . -w "$run_dir/wheel"
python -m venv "$run_dir/venv"
wheel="$(find "$run_dir/wheel" -name '*.whl' -print -quit)"
"$run_dir/venv/bin/pip" install "$wheel[geometry]"
cd "$run_dir"
python "$checkout/examples/clear_volume/demo.py" --pugc "$run_dir/venv/bin/pugc" --work synthetic
"$run_dir/venv/bin/pugc" fetch-pack small --archive /path/to/ugc_meshes_all.zip --out route-meshes.zip
python "$checkout/examples/clear_volume/demo.py" --pugc "$run_dir/venv/bin/pugc" --work native --meshes route-meshes.zip
```

The wheel ran under Python 3.12.16, NumPy 2.5.5 and OpenSSL 3.5.10.
The synthetic post has a 100 × 100 cm footprint, a 200 cm height,
and a base-centred pivot. The native pack SHA-256 was
`d9c28d2dd01faa2fc809815635e37019efcf0d8179994b1db6381254e754c5b5`.
Object 12005 measured **56.2255 × 56.2255 × 295.8595 cm**. Its measured
X bounds relative to the pivot were −36.2278 to +19.9978 cm. The gate
used those bounds to set the two pivots 656.2255 cm apart. The native
clearance box ran from approximately `[50270.00, 50917.09, 1091.56]`
to `[50370.00, 51117.09, 1385.42]` cm.

Both saved gates measured 600 cm between the posts before obstruction,
with the obstruction present, and after correction. The volume check
returned `pass`, then `fail` with only `blocker`, then `pass` after one
`update`. The synthetic correction moved `blocker` to
`[50350, 51300, 1200]` cm. The corrected preview, publication, separate
`verify` and map bytes matched by SHA-256. The hashes below record one
run. A new `init` gives the map fresh creation timestamps.

| Mesh ZIP | Empty map SHA-256 | Blocked map SHA-256 | Corrected map SHA-256 |
| --- | --- | --- | --- |
| Synthetic | `bf1d987162b43f74b62018aee5501e6f2c50b859e3acb49b010d073c57957793` | `968b245286ae52a5c66217583c471e83f1046aac15e5789ea79a37014c43d2a6` | `07322a0777b66c5f0de40b0747bcab140a81c1de6d2a3309072ec067e2982660` |
| Native | `f104bb41e4620d76c5c71f8e07188dbb6ba0af0a7ae820cee4a14d447212f080` | `d3bdaf3e130041552e8ccb1ad0d073e54aa8637d8c2c0e77156dcee91c55225c` | `ff48c13d9160427e39f525995e51977f37faff3f562fe588d82993f8cbf9a83e` |

The measured loop starts with the obstructed binary and counts verify,
import, inspect, preview, publish and verify. Request bytes count
each JSON file read, and authored bytes count each distinct request
once. Response sizes include local paths.

| Gate | CLI calls | Targeted edits | Request bytes | Authored JSON bytes | Response bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Synthetic | 6 | 1 | 1,386 | 693 | 6,185 |
| Native | 6 | 1 | 1,672 | 836 | 6,576 |

The geometry tests exercise face and diagonal contact, tolerance,
rotation with scale and an offset pivot, an opening inside the mesh
bounds, an enclosed solid and a closed cavity. They confirm byte
preservation of the previous pair on a blocked check, missing mesh,
stale base or changed candidate. The base-only wheel returned code 4
with `clear_volume: unavailable` alongside `position: pass`.
The full local suite passed all 105 tests using the verified full mesh
ZIP, the pinned upstream JS codec at `3bd69a10`, the bundled Blender
source fixture, and Playwright.

The two copies of a three-part frame matched explicit `add` operations
in placement IDs, order, decoded transforms, 600 cm gaps, bounds and
clearance results. One copy rotated 90° about Z. The test verifies
preservation of an approved road, imported device and event, and map
settings. Ten copies took **1,368 bytes** of compact recipe JSON. The
same thirty placements as explicit adds took **4,638 bytes**.

```sh
cd "$checkout"
python -m pip install '.[geometry]' 'jsonschema>=4.20,<5'
python -B -m unittest discover -s tests -v
PYTHONPATH=tests python -B - <<'PY'
import json
from test_compose import frame_recipes
for name, recipe in zip(("assembly", "explicit"), frame_recipes("0" * 64, 10), strict=True):
    print(name, len(json.dumps(recipe, separators=(",", ":")).encode()))
PY
python -B tests/benchmark_compose.py --baseline /path/to/cbffb2b/bin/pugc \
  --pugc "$run_dir/venv/bin/pugc" --meshes "$run_dir/route-meshes.zip" --runs 5
```

The repeat of the 100-column benchmark used the two original checks and
the verified nine-mesh pack. All five paired runs produced byte-identical
maps and receipts. Medians were 5 calls, 11,182 authored bytes, 15,692
response bytes and 0.428 s for explicit edits. Compose used 3 calls,
569 authored bytes, 3,791 response bytes and 0.429 s.

The geometry acceptance passed for the synthetic and native meshes.
In-client passability is pending. This run used no PUBG client.

## Agent layout in 1.1

The benchmark builds two rows of 50 native columns (object 12005) from
the same starting project. Both workflows inspect the base, preview the
edit, publish and check the 543.77 cm aisle and the assembly bounds. Each
pair of runs produced byte-identical maps **and** receipts. The explicit
workflow used the executable from `cbffb2b`. The recipe used `array` and
inline checks. Results are medians of five runs with alternating order
on Python 3.12.16 and the verified nine-mesh pack.

| Measurement | Explicit edits | Compose |
| --- | ---: | ---: |
| CLI calls | 5 | 3 |
| Authored JSON, counted once per distinct request, bytes | 11,182 | 569 |
| Combined CLI responses, bytes | 15,644 | 3,759 |

The benchmark counts UTF-8 bytes. Response size includes local artifact
paths and varies slightly with directory names. To reproduce it, pass the
installed executables and the verified meshes.

```sh
python tests/benchmark_compose.py --baseline /path/to/old/bin/pugc \
  --pugc /path/to/new/bin/pugc --meshes /path/to/route-meshes.zip --runs 5
```

In a separate run, `array` seated 100 columns on the island. All four
sampled aisles measured 543.7745 cm with ground contact. For 87 XY
queries across the island and its boundaries, cached point queries and
a full triangle scan agreed on all 80 heights and all seven uncovered
points. A series of 40 nearby queries hashed the unchanged GLB once.

The CLI regressions also cover a failed check after a previous successful
build, incomplete mesh coverage, stale revisions, concurrent writers,
base-only installation, and correction of an imported tower to the exact
reference map. The installed-wheel rendering check decodes a PNG and
three H.264 frames and matches their map hash to the composed binary.

## Gate and tower for issue #1

The demo created a gate map from the neutral template. Re-reading the
binary measured **600 cm** between the inner face planes along +X and
**0 cm** of terrain clearance within a 1 cm tolerance. Ground elevation
at the control point (51000, 51000) was 1064.0625 cm.

The tower correction took the target position `(100800, 1000, 105)` cm
from the decoded reference. The incorrect map returned code 2 and
`side_changed` for `Approach` and `Alongside`. After a single edit
and build, both cameras passed, every other game record matched the
input, and the binary SHA-256 matched the reference. Removing mesh 16087
from the ZIP made the audit return code 4 with coverage for 4 of 6
instances. A damaged receipt returned code 1.

## Benchmarks

AMD EPYC 9V45, 3 vCPUs, Debian x86-64, Python 3.12.14, OpenSSL 3.5.7,
Three.js r187, Chromium 156.0.8078.79, and WebGL SwiftShader. Each
variant was run three times. First-frame time was measured inside
the browser after the render call and before the PNG write. Camera
motion p95 was calculated from 48 renders per scenario. A cold run
opens the manifest and loads its meshes. A warm run renders another
frame with the same open scene.

| Scenario | First frame, cold/warm median | Frame p95 during motion | Draw calls |
| --- | ---: | ---: | ---: |
| Gate | 222.2 / 1.3 ms | 1.3 ms | 8 |
| Tower | 162.0 / 0.9 ms | 0.7 ms | 8 |

The geometry count dropped to zero after each scene closed. The
texture count returned to one, the renderer's base resource.
In a 3,000-instance project, 100 edits took 7.902 s individually and
0.087 s in a batch. The project was written 100 times and once,
respectively. Both projects and both built binaries matched byte for byte.

| Scenario | Variant | Calls | Bytes | Tokens, median | Time, median |
| --- | --- | ---: | ---: | ---: | ---: |
| Gate | Compact responses | 10 | 12,103 | 4,470 | 5.87 s |
| Gate | With an additional full manifest | 11 | 13,530 | 4,970 | 5.69 s |
| Tower | Compact ID lookup | 9 | 10,546 | 3,779 | 6.41 s |
| Tower | Full manifest in place of ID lookup | 9 | 26,791 | 11,055 | 7.63 s |

Both variants of each scenario performed one build and the same
verification steps. Token counts use `cl100k_base`. The three runs
provide initial measurements. CI thresholds are pending.
[Raw benchmarks](acceptance/benchmark.json) · [Batch edit](acceptance/batch.json)

## Verify in PUBG

Acceptance in the target client is pending. Use `gate.pugc` and
`corrected.pugc` with the SHA-256 values from their respective reports.
Open, save, and reopen both maps in the client. Record the client
build, each file hash, the orientation of the asymmetric object marked
+X, gate passability, collision behavior, and materials. Keep the JSON
receipts with the Toolkit files.
[PUBG client verification procedure](https://github.com/sashakykyshka17-pixel/test-private-repository/blob/a660066f7133edaea76805338c05bec4d72cfd5b/docs/PUBG_CLIENT_ACCEPTANCE_RU.md)

## Run geometry acceptance locally

Install the Toolkit with rendering support, Chromium, and FFmpeg with
libx264. [Installation](../README.md#installation)

Put `mod_main_level.glb` and `route-meshes.zip` in your local asset directory.
From the checkout, run the geometry checks with an output directory
outside the repository.

```sh
export PUGCTHREEJS_ASSET_DIR=/path/to/local-fixtures
python -B tests/three_acceptance.py --work /path/to/results \
  --meshes "$PUGCTHREEJS_ASSET_DIR/route-meshes.zip"
```

GitHub Actions runs unit tests, builds the packages, and checks Chromium
and WebGL.

### Issue #19: compact agent transport

Run with separately installed wheels and the verified island and local mesh ZIP.
The benchmark constructs the colonnade once, copies identical map and receipt
bytes into separate directories, measures all stdout including the final
newline with `tiktoken==0.12.0` / `o200k_base`, and reads first/last/first
pages from the saved report without performing verification again.

```sh
python tests/benchmark_agent_view.py \
  --pugc /candidate-venv/bin/pugc --baseline /baseline-venv/bin/pugc \
  --meshes /assets/ugc_meshes_all.zip --island /assets/mod_main_level.glb \
  --out agent-transport.json
python -m unittest discover -s tests -p test_machine_cli.py -v
```

| Probe | Baseline feb73a5 | Agent view | Target |
| --- | ---: | ---: | ---: |
| 8 walls (legacy already used `--compact`) | 2,382 | 340 | ≤600 |
| 20 posts with Cyrillic assembly and role | 3,803 | 627 | ≤800 |
| 98 m walk, including full-report publication | 19,063 | 258 | ≤500 |
| Array schema | 2,626 | 343 | ≤450 |
| Capabilities from a fresh directory | 330 | 248 | ≤500 |

Hash and path token lengths can vary slightly between runs. The route has 197
stations and a contiguous, 129-station `no_support` finding from 3,400 cm to
9,800 cm; 3-row disclosures took 248 tokens each. A next dry-run edit used
75 request tokens in either mode, plus 154 baseline or 153 compact response
tokens. The focused array example succeeded once its advertised revision
placeholder was replaced. Regression tests additionally check all 12 recorded
volume obstacles (legacy still returns ten), exact source-ref inspection,
a failure after 100 passing checks, status parity, non-writing path collisions,
and Cyrillic. These are deterministic CLI checks, not model-usage or success-rate
measurements; the independent clean-context model trial from #18 remains open.

### Issue #21: choose and transform a row

```sh
python tests/benchmark_group_selection.py --pugc /candidate-venv/bin/pugc
PUGC_TEST_ENTRY=/candidate-venv/bin/pugc python -m unittest discover -s tests -p test_compose.py
python -m unittest discover -s tests -p test_batch_edit.py
```

The controlled viewpoint is on the lower-Y side; orientation is not guessed.
For the bare import, two calls discover and lock the chosen row (353 and 327
stdout tokens); the summary locates Y=51,000/51,600 cm, 50 parts each, at
200-cm spacing along X. The snapshot pins source indices 50–99 without
copying the IDs through the model context. The saved selection command used
71 command tokens including its revision pin. JSON request cost was 77 tokens
using the file or 104 for the inline filter, versus 1,402 for fifty explicit
updates. Dry-run/application replies were 309/327 tokens; confirming
`[59800,51700,1200]` cost 263. Hash and path token widths vary by run.
The test compares the exact map and receipt bytes against fifty explicit
updates, preserving the other 50 records and all heights. Separate tests
cover a similar third row, a gap, shuffled order, count/hash/revision
conflicts, device and road protection, mesh-resource refusal, and yaw.
### Issues #26 and #40: frame observations

Run the real Chromium probe against a render installation and query the
original files through a base-only installation of the same wheel. Use a
local Chromium and pre-populated tokenizer cache to keep the run offline.

```sh
python tests/pick_acceptance.py --pugc /render-venv/bin/pugc   --base-pugc /base-venv/bin/pugc --chromium /local/chrome-headless-shell
PUGC_PICK_TEST_ENTRY=/base-venv/bin/pugc python -m unittest discover -s tests -p test_pick_index.py
```

On the 320 × 180 controlled gate scene, changing only gate-a's Y by +300 cm
made gate-b go from **0 to 200 observed pixels**. The 100-pixel condition
returned 2 and then 0, and pixel `[160,90]` changed from gate-a to gate-b.
The selected sample pixel for each region row returned the same source ID.
With explicit target-only renders, measured retained pixels agreed with the
complete frame; a mask from the other revision was refused. The annotated copy
was rejected with the original index. The 2× crop was 64 × 88, a contact-sheet
panel click resolved through its paired original, and its caption resolved to
background. The base-only query exported a source reference that resolved
after a binary-only import.

The tested rectangle reply took **263 o200k_base tokens** and ten successive
queries produced identical output without a browser. A separate generated
three-visible-ID fixture used **370 tokens**. Tests also exercised rotated and
clipped orthographic views, available and unavailable alpha cutouts, terrain,
water, missing meshes, a truncated or unknown-code plane, and swapped
identical-color captures with different instance tables. The recorded pixels
are renderer observations, not game physics or human sightline/composition
scores. The separate #27 B/B2 case and human blind walks were not rerun in
this fixture; automatic release/draft gating is outside this command.

### #40: reusable signed viewsets and blind-rating procedure

`examples/signed_viewsets/replay.py` runs the five-bench fixture end to end with
the installed public CLI, a local Chromium and actual source meshes:

```sh
python examples/signed_viewsets/replay.py --pugc /render-venv/bin/pugc \
  --chromium /local/chrome-headless-shell --meshes ACCESSIBLE_MESHES.zip --out new-run
```

One marked original, a separate marked copy, its short pick reply, source
reference, edited/unmodified receipts, and three views each of the original,
conflicting and edited map are separate evidence. The source reference is
resolved after binary-only import. The replay rejects a foreign projection,
outdated pair on a new map, derived marked PNG, mixed panel files, and
mislabeled projection; background has no target. It forces one stale edit,
reacquires the same bench on fresh evidence, and verifies the new original and
exact intended change without editing any neighbor in that second operation.
The A/B capture conditions must match. This remains a controlled geometry
presentation (no material assets requested), not a visual score, an external
map study, or a client test.

For **two independent blind assessments** use two people who have not seen the
map history, annotations or answer key; record separately if an assessment is
from a model, with model/settings/input policy, not as a human rating. Do not
have the same person score both packets, do not share one assessor's ratings
with the other, and do not expose original file metadata or provenance. Only
the coordinator should have the researcher key:

```sh
python examples/signed_viewsets/blind_packets.py --pugc /render-venv/bin/pugc \
  --first new-run/current/viewset.json --second new-run/after/viewset.json \
  --out two-packets --key researcher-only.json
```

Use the same display size, order rules and rubric for each assessor. Share
`assessor-1` and `assessor-2` separately without the key. Each sees both
conditions and one anonymous hidden repeat (contrasting conditions across the
packets). Capture source images are copied as pixel-only PNGs with neutral case
labels. Collect per-view evidence plus the three ordinal scores (readability,
composition, visual finish), in order, before revealing which condition each
case is. Report paired A/B differences and absolute between-assessor differences
by criterion, repeat drift per assessor, missing scores/views and the original
ratings. For a single fixture these are descriptive differences, not a
generalized reliability or preference claim. If independent people or two
independent clean-context model sessions are unavailable, mark the respective
experiment **not run**; packet generation and CLI repeatability are not
ratings or evaluator independence.

#### Recorded model-only blind replay

Two separate blind review sessions using the same **Terra 6.1 Low** backend
scored only their respective anonymous packet, rubric and review order. The
coordinator matched each case to the source manifest and hidden-repeat role
after the reviews. The [released anonymous ratings](acceptance/signed-viewset-blind-results.json)
preserve the scores, case order and decoded condition assignments. Recompute
the descriptive checks without either reviewer:

```sh
python examples/signed_viewsets/summarize_blind.py docs/acceptance/signed-viewset-blind-results.json
```

Both called it a tie. All cases scored 4 for readability, 3 for composition,
and 3 for visual finish; there were no missing scores or views. Absolute
hidden-repeat drift was **[0, 0, 0]** for each reviewer (the first condition was
repeated for A, the second for B). Absolute differences between reviewers
were **[0, 0, 0]** for each condition; each reviewer's second-minus-first
differences were also zero. Both noted that the benches read separately in
axonometry, but rear benches overlap at eye level and the image contains
considerable empty space. One noted weak plan contrast; the other noticed
uneven thin edges. These were two sessions on one backend and one controlled
fixture, not two kinds of model, human testing, PUBG-client testing, or proof
of artistic superiority.
### Issue #32: registered XYZ, then sampled support

Use the installed render and base-only wheels. For the gallery run, generate
the B and B2 binaries and their receipts using the control recipe in
[#27](https://github.com/dokerrrrr/pugcthreejs/issues/27). The acceptance script
copies those files before use and captures a single fixed entry camera per map.

```sh
PUGCTHREEJS_ASSET_DIR=/local/assets python tests/depth_acceptance.py   --pugc /render-venv/bin/pugc --base-pugc /base-venv/bin/pugc   --chromium /local/chrome-headless-shell --island /local/assets/mod_main_level.glb   --gallery-dir /local/gallery --gallery-meshes /local/assets/ugc_meshes_all.zip   --baseline-pugc /id-only-venv/bin/pugc --out depth-results.json
python -m unittest discover -s tests -p 'test_pick_*.py'
```

Measured in local headless Chromium 151 with an installed wheel. The rotated
synthetic deck has a known Z plane and a non-unit model scale. Independent
analytic ray/plane intersections gave maximum observed XYZ residuals of
**0.36935 cm perspective**, **0.09565 cm orthographic**, and **0.10995 cm** at
a camera-to-target distance of **1,998.906 cm**. Reprojecting returned points
hit the original pixel centers. The suite also checks the alpha cutout and
the surface behind it, missing geometry, background, the last in-bounds
pixel, invalid and truncated depth, and refusal with a weak near/far range.

| Fixed gallery pixel | ID | X cm | Y cm | Z cm |
| --- | --- | ---: | ---: | ---: |
| B [320,280] | pier | 57,979.5465 | 51,000.7679 | 123.0148 |
| B [470,280] | pier | 57,979.5156 | 51,231.1143 | 123.0215 |
| B2 [470,280] | bench | 57,878.3691 | 51,198.6253 | 145.0889 |

The installed ID-only baseline returned the same pier record at the first
two pixels and no XYZ. An independent `area` on the confirmed pier reported
**123.0554661 cm** across 64/64 samples. Separate, unmerged #23 and #32 source
entry points agreed on that rectangle, revision, coverage and heights.
The B point reference was refused in B2 before writing. On terrain the
observed depth height differed from the native terrain query by **0.00297 cm**
at one dry control point. The anchored prop was written once and
`verify footprint_support` passed on the resulting binary. Water returned
an observation but was refused as support. An oversized sampled footprint
was also refused, leaving the source project unchanged.

| Transport measurement | ID-only | Depth-enabled |
| --- | ---: | ---: |
| Synthetic 192 × 108 index | 1,196 B | 8,152 B |
| Synthetic PNG | 1,275 B | 1,275 B, identical decoded pixels |
| Gallery B 640 × 360 index | 6,656 B | 44,031 B |
| Gallery B PNG | 101,858 B | 101,858 B |
| Synthetic pick reply, o200k_base | 108 tokens, no XYZ | 219 tokens, including saved reference |

The sampled synthetic run measured about 0.10 s for the point command,
0.24 s for placement, and 0.38 s/267 tokens for the `area` query already
given an XY. One gallery render took 1.95 s without depth and 2.10 s with it.
These are single-run wall times and CLI token counts, not a broad speed claim,
image token conversion, or a controlled model/manual search comparison.
No game client or triangle-normal orientation was tested.
### #28 compatibility with the published #24 and #22 contracts

```sh
python -m unittest discover -s tests -p 'test_extension_contracts.py' -v
```

The default suite uses test-only fragments in `tests/fixtures/extension_contracts/`,
with all transitive references for the exercised rules. No sibling Git history,
network, or special environment variables are required in shallow CI. The
fragments omit verification checks and unrelated operation alternatives.

To additionally run against the full published schemas and verify each fragment
and its pinned Git blob, pass the original files byte-for-byte:

```sh
schema=docs/schemas/game-space-v2.schema.json
git show 2c182bf2e77b6cdcc52aaabe0c6ccb70e671849e:"$schema" > /tmp/pugc-joint-schema.json
git show 03aa68f7289f1dfe3e8fd2a3fe69d4deb67d8a81:"$schema" > /tmp/pugc-palette-schema.json
PUGC_JOINT_SCHEMA=/tmp/pugc-joint-schema.json PUGC_PALETTE_SCHEMA=/tmp/pugc-palette-schema.json \
  python -m unittest discover -s tests -p 'test_extension_contracts.py' -v
```

The source Git blob IDs are `1d4734af066fd0b74c27fbfd340cc24592764804` (#24)
and `d16b23c91ce60e3f663602d1bcf99255d8432134` (#22). If the sibling commits
are unavailable locally, those variables may instead point to exact copies
of the complete original files.

Verified without loading geometry: exact attachments to previously placed
IDs (including array/assembly IDs); the two ordered span targets; subsequent
updates/deletes of the newly declared ID; precise target pointers and broken
producer dependencies; no guessed identity effects for arbitrary schema-valid
operations. Shape validation can read a palette slot reference without
resolving it. The palette producer's already-compacted role/slot rows survive
the agent formatter, and a full report cannot alias a palette input, even
when the path is missing or a hard-link alias. This does **not** exercise
joint alignment, palette ranking/resolution, or publication of a scene using
both extensions together.
