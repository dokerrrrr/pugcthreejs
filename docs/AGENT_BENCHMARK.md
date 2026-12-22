# Issue #18: five matched CLI transport scenarios

This is a **scripted CLI comparison**, not an experiment with a model or a
measurement of billing. The fixed tasks are in `tests/agent_scenarios_v1.json`.
The short [recorded public result](acceptance/issue18-matched.json) contains
the wheel, task, input and output digests, tests and CLI transport figures.
Raw argv, absolute input or installation paths, raw stdout/stderr, and
unpublished event transcripts are not part of that report.

## Reproduce

Use the benchmark extra (`tiktoken 0.12.0`) and four verified installed CLI
executables, rather than the source tree's ordinary `pugc` by accident.
Supply a real local Chromium executable for the pixel case. On hosts whose
system Chromium is a stub, use an installed headless-shell binary.

```sh
python tests/benchmark_agent.py \
  --baseline "$BASELINE_PUGC" --pugc "$NATIVE_CANDIDATE_PUGC" \
  --clear-pugc "$GATE_PUGC" --pixel-pugc "$PIXEL_PUGC" \
  --baseline-revision "$BASELINE_REV" --candidate-revision "$NATIVE_CANDIDATE_REV" \
  --baseline-wheel-sha256 "$BASELINE_WHEEL_SHA" \
  --candidate-wheel-sha256 "$NATIVE_CANDIDATE_WHEEL_SHA" \
  --clear-wheel-sha256 "$GATE_WHEEL_SHA" --pixel-wheel-sha256 "$PIXEL_WHEEL_SHA" \
  --chromium "$CHROMIUM" \
  --out work/private-traces.json --public-out work/public-facts.json
```

The run is nonzero if any of the five scenarios fails or cannot run. A
missing browser is not a successful pixel check. The optional `--events`
input counts only explicitly observed direction-labeled text and is not
included in the public projection. Do not publish the private trace.

## What makes inputs and outcomes comparable

- **Select wall:** compare the baseline's compact JSON against the
  candidate's agent view for the same query and limit. Check eight equivalent
  rows and preserved dimension provenance, not sub-centimetre equality of
  rounded catalogue dimensions. The uncompact baseline is transport-only.
- **Place array:** one initialized project and one byte-identical compact
  array request are used for both wheels. Check 100 ordered IDs, transforms
  and metadata plus the exact written map and receipt. The 100 explicit
  adds are a transport-only control, not the primary baseline.
- **Shift row:** compare 50 explicit relative-to-the-same-project updates
  with the candidate's `transform_set`. Require equality of all 100 ordered
  records and both output files. A tampered count must be rejected with
  matching process/response code 1, no output and unchanged input.
- **Clear gate:** seed an untouched initialized base, mesh ZIP, checks, and
  one original blocked native pair once. Both wheels receive the same
  recipes for empty/blocked verification rebuilds, and both actual repairs
  import the same original blocked map **with its sidecar**, even at the same
  locator. Require equal imported project and repair request bytes. Compare
  **all three** corresponding map/sidecar pairs without normalizing or
  deleting any stored timestamps. Verify the same 600 cm gap at every stage,
  with clear/blocked/clear outcomes; the middle verification must return
  code 2 and identify only `blocker`. This is the same underlying
  verify/import/repair workflow on two wheels, not evidence of a different
  #20 candidate UX or a predicted author saving.
- **Pixel pick:** make the named and receipt-free fixtures once, then replay
  the same map, native mesh and camera/check inputs on both wheels. Each
  mode verifies the original center hit at record 1 and the new center
  hit at record 0 after moving only the chosen record. Require identical
  repaired maps and receipts across wheels, plus the final saved-position
  check. The receipt-free branch really has no source sidecar. The
  technical frame and index sizes and hashes are reported separately;
  matching native records and hits does **not** require byte-identical
  renderer products.

## Costs and interpretation

Count CLI stdin, explicit file operands and stdout/stderr separately.
An existing input operand is observed **before** the command; a file
produced by that invocation must not be mistaken for input. Trace file
counts are logical operands, not bytes on a network. The wall, array and
row units report explicit CLI calls; the gate and pixel examples also trace verification/rebuild calls and keep
the one-time shared fixture preparation outside the two replay traces.
Binary images have byte and dimension evidence only, never derived
model-image token counts. The source/fixture estimates are not claimed as
authored or seen text. `authored_tokens`, `seen_tokens`,
`model_image_exposure`, and `exact_billing` are all `null` in the public
record. An all-scenarios score remains undefined even when 5/5 technical
cases pass. There is no cross-scenario author-cost or 60% savings claim.

## Recorded technical result

The matched pilot completed **5/5**, with Python 3.12.16, Chromium
151.0.7922.34 and the four installed wheel artifacts pinned in the report.
All four CLIs display `pugc 1.1.0`; their source revisions and wheel hashes
identify the distinct artifacts. Gate empty/blocked/repaired binary and
receipt bytes matched in every cross-wheel comparison, and the intended
600 cm opening was measured on all three maps. Both repaired pixel modes
also matched natively, while the center pick moved from record 1 to 0;
the index format/size and renderer outputs are reported separately.

| Scenario | Calls (base / candidate) | Request text (public o200k proxy) | Stdout text (public o200k proxy) |
| --- | ---: | ---: | ---: |
| Select wall | 1 / 1 | 0 / 0 | 2,382 / 340 |
| Place array | 2 / 2 | 112 / 112 | 369 / 334 |
| Shift row | 2 / 2 | 1,400 / 102 | 374 / 426 |
| Clear gate | 9 / 9 | 5,116 / 5,116 | 3,431 / 3,423 |
| Pixel pick | 40 / 40 | 12,349 / 12,323 | 9,680 / 10,229 |

The request columns exclude argv and include repeated explicit textual file
operands where the example passes filenames, not an interpretation of what
any author read or wrote. The shift-row expected-count refusal is recorded
separately from its accepted path. The clear-gate center check's code 2
and the pixel source-obstacle findings are expected controls, not failed
scenario runs.
