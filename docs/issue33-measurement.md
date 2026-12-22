# Irregular placements: keep ordinary Python and add; do not add a production grammar

**Decision for #33:** the proposed table did not reach the registered 15% saving over a strong prepared
Python path at either 12 or 48 manually positioned props. This is a repeatable, matched **scripted text
protocol**, not measured model billing, wall time of a human author, or proof about every map.

The immutable 12-row example in the original issue reproduces exactly at tiktoken 0.12.0,
o200k_base, compact JSON, no trailing newline: **473** ordinary explicit add tokens, **250**
proposed-table tokens, **254** for the exact Python comprehension *including* `ops=`.
That is four tokens relative to standalone Python, not a 15% saving.

## Matched extended experiment

The two input paths are genuinely independent. The tabletop prototype decodes defaults and named
columns (including reordered columns) and maps them to ordinary adds. The strong Python path reads a
literal row list and uses its own ordinary fixed comprehension. Both use a prepared field validator
so the prototype cannot win solely by being handed better errors. No supplied Python text is executed.
Both then call the **same unmodified installed main CLI**, on the same underlying base bytes,
using the same paths for canonical outputs. No proposed operation is registered in the actual CLI.

| Actual o200k counts | 12 irregular placements | 48 irregular placements |
|---|---:|---:|
| Proposed table, full compact request fragment | 364 | 1,453 |
| One-off Python comprehension with data literally in the source | 370 | 1,459 |
| Prepared Python, just its actual row data | 330 | 1,419 |
| Full cold scripted text: table / prepared Python | 4,083 / 4,052 | 5,194 / 5,163 |
| Full warm scripted text: table / prepared Python | 4,038 / 4,004 | 5,149 / 5,115 |
| Cold gain vs prepared Python | **−0.77%** | **−0.60%** |
| Warm gain vs prepared Python | **−0.85%** | **−0.66%** |

Each cold price adds the actual concise teaching text: 45 tokens for the table, 48 for Python. Warm
assumes the same instruction is already present; this is not a measured cache discount. Included:
initial payload, a bad row, the actual diagnostic, corrected row, one ordinary update of `p7` and
stdout/stderr of the shared build, validate and re-import sequence. File-generated expanded JSON does
not count as hand-authored text; duplicate transport is not charged as billing. Even if all shared
CLI output is excluded, cold totals remain 549/518 and 1,637/1,606 (table/Python). CLI token counts can
vary slightly with paths and revision spelling on rerun. An independent fresh-directory rerun reproduced both pairs and all error outcomes, with cold/warm gains −0.76%/−0.84% (12) and −0.60%/−0.67% (48). Neither the ordinary input nor the experimental table is attributed actual model token use. The original 12 source coordinates and
model IDs are preserved; both conditions use rotations, uneven scales and the Cyrillic group `Двор`.
The 48-case is a deterministic extension, not an independent sample of 48 real authors.

The shared startup/control, secondary native negative control and mechanically generated files are excluded from the scripted-text total; their correctness is still checked. Full files are parsed internally, while the corrective protocol sends a row delta. The cost of writing a reusable helper from scratch, time to learn a language and human error rates are not measured.

**Acceptance actually run.** In each case the fresh source map and receipt match byte-for-byte across
the independently lowered requests. At middle rows 6 and 24 a two-component scale returned its exact
row/column; separate unmodified native compose also returned `invalid_edit` and left the prior pair
unchanged. Each arm independently re-imported its output, changed the scale of `p7` with ordinary
`update`, verified the new pair and re-imported the written binary. Only p7 changed; the final map
**and** sidecar again matched across arms. A colliding native array ID was refused without replacement.
A genuine `place_assembly` control matched 12/12 and 48/48 native poses, but all stable receipt IDs
differed (e.g. `p7/part` vs `p7`); it cannot silently stand in for this arbitrary-ID job.

## Use the strong ordinary path

Save rows shaped `[placement_id, model_id, [x,y,z], yaw_deg, [sx,sy,sz]]`. For example:

```sh
python examples/irregular_rows.py project.json rows.json --assembly Двор > recipe.json
pugc --json compose project.json recipe.json --out courtyard.pugc
pugc --json validate courtyard.pugc --receipt courtyard.pugc.json
```

[Example generator](../examples/irregular_rows.py) · [measured component-level report, hashes and errors](../benchmarks/irregular_rows/observed.json)
· [actual independent converters](../benchmarks/irregular_rows/arms.py). Reproduce with an installed
unmodified CLI and tiktoken 0.12.0:
`python benchmarks/irregular_rows/run.py --pugc /path/to/pugc --work NEW_DIRECTORY`. The runner
requires a **new** directory. It retains the original and corrected pairs for each arm there; it never
removes another run. The public report omits absolute paths, binaries and raw source projects.
