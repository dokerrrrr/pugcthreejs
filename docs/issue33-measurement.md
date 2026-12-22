# Issue #33: local comparison, no syntax change

This is a screening measurement, not a feature implementation or a general benchmark result. It follows the issue's fixed `o200k_base` / `tiktoken 0.12.0` token-count method. It does not include model-authored or model-seen tokens: no model event was instrumented.

## Results

| Irregular details | Explicit compact `add` operations | Python comprehension with literal row data | Proposed `add_rows` projection | Proposed reduction vs strongest Python control |
| ---: | ---: | ---: | ---: | ---: |
| 12 | 620 | 370 | 364 | 1.62% |
| 48 | 2,573 | 1,459 | 1,453 | 0.41% |

The 12-row table starts with issue #33's p0–p11 IDs, object IDs, coordinates and yaw values. To exercise the additional requested forms, this pilot adds uneven scale triples and Cyrillic assembly `Двор`. The 48-row table is a deterministic continuation of those 12 rows, not an independent sample. All three encodings represent the same row information; the Python control uses one comprehension and a literal nested list, while `add_rows` uses one shared `defaults`/`columns` declaration.

Even before charging a user for learning an unimplemented syntax, `add_rows` does not approach the required 15% reduction against the strongest comparable Python path. At 12 rows it saves 6 tokens; at 48 it saves 6. It is therefore a no-go for grammar expansion. Keep ordinary `add` and the documented Python-generation approach. This screening result is not a claim about all workloads.

## Error and workflow accounting

An invalid `p7` row and its corrected row would be represented in every approach, as would the single `update` recipe; those common bytes/tokens do not change the relative input result above. No validated `add_rows` parser exists to measure a real error response, so no invented diagnostic or training cost is credited. In a real end-to-end comparison, syntax explanation, CLI stdout/stderr, repair, and any repeated context must be measured from actual events and kept separate from authored-input token counts.

`place_assembly` is not an equivalent control for this task: its placement semantics allocate/derive IDs and cannot preserve the specified arbitrary per-row IDs. It is excluded rather than credited with a misleading token win.

No repository code, grammar, or runtime behavior was changed for #33.
