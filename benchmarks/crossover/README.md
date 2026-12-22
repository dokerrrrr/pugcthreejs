# A falsifiable authoring crossover (issue #42): measured pilot, not an adoption verdict

**Question.** If a strong Python generator is available in either condition, will an author choose a native
repeat primitive for an unfamiliar static motif, and still preserve an exception through publication?
The two briefs are an 11-station open cove and a graded, bent path; both contain an original-slot skip,
a per-part height curve, a one-slot exception and an original object to preserve. Production decisions
about solver, continuous geometry, native motifs, all catalogs or all authors cannot be made from this pilot.

## Frozen conditions and actual outcomes

The [registration](registered.json) includes both arms, four independent author IDs, counterbalanced
brief and condition order, and SHA-256 of the original briefs/common helper. The same **1,372-byte /
458-o200k-token** [stdlib generator](strong_repeat.py) was available in each condition; it is not a free
advantage to the new adapter. All authors were fresh sessions of the **same Sol 6.2 Medium backend**,
not people or four different models. Each got one new case in a separate directory, then the other
case in the same context, with no adjudicator feedback or scores from others. The CLI was named
`pugc` in both conditions; capabilities can reveal the arm. Authors were instructed not to inspect
other workspaces; this was procedural blinding, not a hardened isolation or secret from the experimenter.
Fresh and returning refer to the experimental session, not a model with zero prior CLI knowledge.

| Author, sequence | Cold case | Returning case |
|---|---|---|
| A | main, cove: pass | repeat available, lane: pass |
| B | repeat available, cove: pass | main, lane: pass |
| C | main, lane: pass | repeat available, cove: pass |
| D | repeat available, lane: pass | main, cove: pass |

**All 8 outputs passed a separate native audit**, including the 31/28 object counts, stable part and
assembly IDs in source order, XYZ, orientation (quaternion sign equivalents), scale, the skipped slot,
the individual shade exception, original base-file SHA, and the complete pre-existing native record
and top-level data (compared to each trial's own exact base). Separate CLI validation was required.
Do not require the independently authored binaries from different runs to have identical SHA:
equivalent numeric text can differ, and the independent init calls straddled two consecutive original
creation timestamps. The timestamp clusters were balanced across arms and preserved, **not stripped**.

| Recorded CLI traffic (4 runs per arm) | Main + helper | Repeat available + same helper |
|---|---:|---:|
| Installed CLI calls, including help and errors | 35 | 29 |
| Nonzero CLI calls | 2 | 4 |
| stdout + stderr, all calls, bytes | 57,273 | 29,754 |
| Sum of CLI process wall time, ms | 3,374.54 | 3,251.64 |
| Median per-trial CLI process total, ms | 896.44 | 545.53 |
| Observed author/billed model tokens | unavailable | unavailable |

Only **one of four repeat-available runs actually used native repeat** (D1). A/B used ordinary
generated project+build; C used ordinary assembly poses/updates. D used the available primitive on
the lane, then discovered its absence on ordinary main and successfully switched to a generated
assembly recipe on the cove. Some nonzero calls were legitimate capability discovery. The new arm
also has compact replies that baseline main lacks. **These transport differences do not establish
savings in author context, total model runtime, or cost, nor superiority of the repeat primitive.**
Tool-startup or sandbox denials that never executed the instrumented CLI cannot be counted in
the command log. Attempts, including failed CLI calls, argv, response sizes, timings and output
fingerprints are in [author-attempts.json](author-attempts.json); no private reasoning is recorded.

## Mechanical capacity, separately

A normal CLI-generated project with one static prop of placement weight one is repeated to 1k, 3k
and 10k internal records. A separately installed scene-IR reader must retain **every** record.
Ordinary unchanged main independently attempts native build and validates each written file. Each
data point below is five Linux subprocess runs, nearest-rank p50/p95; p95 here is just the maximum
of five, not a population estimate. Peak RSS includes interpreter overhead. These benchmark
conditions are not evidence of game loading, frame rate, author quality or input token consumption.

| Props | Scene IR read p50 / p95 (ms) | IR p95 RSS (KiB) | Native build p50 / p95 (ms) | Native outcome |
|---:|---:|---:|---:|---|
| 1,000 | 120.32 / 165.03 | 22,316 | 133.22 / 152.73 | validated, 5/5 |
| 3,000 | 174.11 / 226.46 | 33,232 | 268.92 / 288.98 | validated, 5/5 |
| 10,000 | 484.04 / 614.49 | 70,168 | 367.70 / 450.14 | expected 10,000/3,000 refusal, no map or receipt, 5/5 |

[Raw process results](scale-observed.json). This is a successful **internal 10k read**, not a
successful 10k native level. Public CLI wheel SHA-256 per role: unchanged main
`99c4919f5e61eb4a8c00859ba42c6fcab3ae120e8998a73b743f4aa44b23778f`; IR reader
`8b34186740c7233261919889f207c0346d4f07ee1b744d3c05b51ec6d02c65f8`;
repeat-available author pilot `e081190efc0335520adffad00fda0022785e7e74fa78682d474676925fc3785e`.

## Reproduction and remaining gates

- `python repeat_pilot.py register` reproduces registration. `python repeat_pilot.py prepare NEW_DIRECTORY MAIN_PUGC REPEAT_PUGC`
  allocates runs; provide the appropriate folder, brief and common helper to each fresh author and
  wait for their first output before releasing the second. `python repeat_pilot.py collect DIRECTORY`
  retains all scheduled runs including incomplete or failed attempts. Run the judge with the toolkit
  installed. Publicly reading the briefs before a future trial makes that trial familiar, not hidden:
  prepare different frozen briefs for a new blinded series.
- `python scale.py --baseline /path/to/main/pugc --ir /path/to/ir/pugc --repeats 5 --out NEW_REPORT.json`.
- **Not run as counterbalanced author trials here:** genuinely fresh native-motif extraction, continuous
  modeling, bounded solver, unfamiliar catalog/terrain, or a change of model backend. Sibling issue
  fixtures test parts of those interfaces, not general authoring superiority. The separate anonymous
  model visual scores in #40 are not human taste nor hidden ratings of these eight author outputs.
  No human reviewer, real PUBG PC session, or provider-billed API series was available.
  Current choice: retain ordinary Python and native primitives as alternatives; broader architecture
  supremacy and aesthetic benefit remain **indeterminate**.
