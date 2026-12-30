# Fixed benchmark for offline atlas search (#79)

There are 86 test entries from 51 scenarios. This suite compares two
implementations: the original `pugc atlas find` pinned at
`34fddd3e073ad4a2a0b1a7c3571236b2f524226a` (`1.3.0+sector.17`), and
the deterministic bilingual/pixel candidate. At the user's direction no local
machine-learning model was run through the benchmark, shipped, or added as a
dependency. No runtime image upload, weight download, cache on disk, or map write.

See also the [independent author-workflow check](author_review/README.ru.md): ten frozen prompts in single and multipart commands, directional colour evidence, strict IDs and sampled opening witnesses.

## Reproduce

Run from the checkout containing this directory, with Python ≥3.11 and Pillow
(from the existing optional `[geometry]` installation). The text-only atlas
still does not need Pillow. Tests have been run on Linux.

```sh
work=$(mktemp -d)
GIT_LFS_SKIP_SMUDGE=1 git worktree add --detach "$work/pinned" 34fddd3e073ad4a2a0b1a7c3571236b2f524226a
python benchmarks/atlas_search/run.py baseline --baseline-repo "$work/pinned" \
  --workers 3 --out "$work/baseline.json"
python benchmarks/atlas_search/run.py compare --baseline-repo "$work/pinned" \
  --baseline-report "$work/baseline.json" --out "$work/candidate.json"
# Compare the actual installed release binary (clean environment; no PYTHONPATH):
python benchmarks/atlas_search/run.py production --baseline-repo "$work/pinned" \
  --baseline-report "$work/baseline.json" --pugc /path/to/venv/bin/pugc \
  --expect-version '1.3.0+sector.17.1' --out "$work/installed.json"
python -m unittest discover -s tests -p 'test_atlas_search_benchmark.py'
```

The same `--pugc` selector can also measure an installed .17 wheel in the baseline arm.
The runner verifies the exact original clean git commit and hashes every
fixture. It regenerates a synthetic temporary project with deterministic
timestamps and exactly one budget unit spare, then tests that the pinned
`pugc --json atlas find` reads it. Each pinned call is a fresh command, separate
from the candidate's single warm process. Do not compare those timings as if
both processes included startup. Model weights are not required. A material
rebuild after #78 does not invalidate the baseline; its candidate-side
measurements are recorded separately, and the same geometry/profile is checked
before comparing. Top-level measurements/profile/labels hashes always identify the
pinned audit oracle. The invoked executable, its actual atlas info and (for a
standard installation) the installed catalogue hashes are reported separately
under `cli_runtime`. SHA and timings can be found in the result reports.

Compare fresh-process timings with `python benchmarks/atlas_search/timing.py --out "$work/timing.json"`.
Use `--pugc /path/to/venv/bin/pugc` there to time the installed command.

Regenerate the nine synthetic image fixtures (optional, requires NumPy, a C
compiler, Pillow, and the canonical native archives already available locally):

```sh
python benchmarks/atlas_search/views.py --pinned "$work/pinned" \
  --asset-dir /path/to/authorized/archives --out "$work/frames"
```

The nine images use new orbit directions, camera distance and per-image
compositing, independent of the indexed atlas thumbnails (see exact choices in
[cases.json](cases.json)). Compare hashes with
[fixtures.sha256.json](fixtures.sha256.json) when using the same renderer,
Python imaging libraries and compression libraries. The fixed RGB/alpha files
already bundled here are the benchmark inputs; regeneration is not necessary
for replay. They are not PUBG client screenshots. [Real-photo provenance and
licensing](photos/SOURCES.md) is separate.

## What is scored

- The tracks isolate exact objects, new descriptions, reused objects and
  visible patches, and image recognition. Names, shape evidence, the known
  rendered props and actual photo content determined the accept lists before
  rankings were measured. A surface generally requires an accepted ID **and**
  the designated native face. The RU/EN pairs are correlated. Unlisted IDs are
  unjudged, not necessarily unusable.
- `top1` and `top5` count hits at the two cutoffs. Rating family variety relies
  on the pinned catalogue names, not the number of unique IDs. The replay also
  reports acceptable families, to avoid giving credit for irrelevant variety.
  The two rendered crops are in the patch track. Confirmed camera photographs
  (positive n=5) are reported separately from render composites and the
  isolated product illustration. The corpus is a small, deliberately difficult
  stress test, not a representative estimate for all possible free text/photos.
- The independent hard audit recomputes whole bounds and visible patch extent,
  checks the centred empty rectangle directly from the depth mask, and verifies
  profile scale, uniformity, weight, fixture budget, groups, destructibility, and
  required stretch warning where requested. A projected void is not a proof of
  PUBG collision clearance. Structurally impossible negatives and unsupported
  semantic requests are scored separately.
- The release gate retains all passing exact controls, requires new RU and EN
  text gains and real-photo gains separately, disallows new open-catalogue
  false positives, disallows all hard violations or name leaks in blind mode,
  and forbids top-five regressions across the reuse or patch tracks. The independently evaluated
text-only release gate replaces the photo improvement requirement with unchanged
previous photo hits, leaving the photo path untouched. A fixture
  gate is not evidence of client playability or a license to place props
  automatically from a photograph.

## Results

[Measurements and camera review (Russian)](observed/RESULTS.ru.md),
[original CLI](observed/baseline.json), [released text-only CLI](observed/production.json),
and [off-path photo experiment](observed/experiment.json). The extra independently
written text checks can be replayed with
`python benchmarks/atlas_search/independent.py --baseline-repo "$work/pinned" --out "$work/independent.json"`.

## Candidate channels

Long ordinary descriptions can use normalized English/Russian words, groups of
shared aliases, catalogue cues, term rarity and reliable directional color.
The candidate does not inject target IDs or whole phrases. Exact/strict
requests and explicit whole-size, opening, surface and scaling fits retain
their original path. `--atlas-engine classic` disables only the new text fallback.
The ordinary CLI does not use the experimental photo ranker. For image experiments, supplied alpha is used when
present. Otherwise approximate foreground masks compare local/global
backgrounds; the benchmark does not claim to segment objects reliably in a
wide frame. Fixed masks, outlines, expected aspect ratios, and silhouettes
from multiple native faces and perspectives are compared independently of
placement constraints. Color starts from sufficiently known directional material samples. Interior color/texture
is read only from orthographic faces with complete sampled material coverage; unknown
faces and perspective previews cannot contribute diagnostic pink/gray as color evidence.

All fitting and budget checks keep their existing meanings. The candidate
suggests native IDs only and does not edit a map, propose placement
operations, or contact any service.
