# Revision-bound compose candidates

A candidate is an explicit, separate directory, not the current project's
latest build. A new candidate does not replace a map, a previous candidate,
or the original editable source. A plain compose preview still writes
nothing; `compose --out` still follows its original direct workflow.

```sh
pugc --agent compose base.json recipe.json --save-candidate work/a
pugc --agent resume work/a
pugc --agent report work/a/report.json --check gate-center --field obstacles
pugc --agent revise work/a patch.json --save-candidate work/b
pugc --agent resume work/b
```

The parent directory for a new snapshot must already exist. Geometrically
valid maps with a failing or unavailable check can be saved for inspection:
the command still exits 2 or 4 and the snapshot is marked `rejected`.
Bad authoring input exits 1, a stale revision exits 5, and neither leaves a
candidate directory. Keep rendered images, picks, reports exported by
`--full-report` and later candidates outside this directory. Render using
the ordinary `preview work/b/map.pugc …` command if needed; resume/revise
do not launch a renderer.

## Addressing and patches

A reference recorded in evidence for this exact map can be resolved without
guessing a stable ID. Supply all three values to `resume`:
`--candidate-sha256 HASH --pugc-sha256 HASH --record-index INDEX`. Selection is
zero-based. If an insertion or deletion makes older evidence refer to
another map or candidate, reselect from new evidence. This is distinct from
the existing import `source_ref` path.

```json
{"schema":1,"append":[{"op":"update","id":"blocker","fields":{"at_cm":[50350,51300,1200]}}],"only":["blocker"]}
```

- `append` is an ordered list of ordinary native operations.
- `replace` is optional. For example,
  `{"pointer":"/operations/0/fields/yaw_deg","expect":0,"value":25}`
  replaces exactly one existing value after checking the type and value.
  Replacement roots are inherited operations and assembly definitions;
  checks cannot be dropped, replaced, or weakened through a patch.
- `only` is optional. It forbids any additional changed placement IDs
  after expansion, including an unmentioned relative follower. The check
  compares decoded game records and exact receipt metadata, not simply
  the named target of each patch line. A scope conflict does not make a child.
- Diagnostics on supplied input refer to `/append/…` or
  `/replace/…/value` in the patch; inherited issues refer to their sealed
  `recipe.json` pointers. The full diagnostic identifies the owning file.
- A candidate can use an inline `transform_set` selector. A
  `transform_set.selection_file` is not a frozen dependency; candidate
  commands reject it explicitly. Ordinary compose/edit still accept it.

## Identity

`candidate.json` records schema version 1, the exact parent ID, hashes and
relative names of sealed files, verification state, allowed object IDs,
and source operation/part information for expanded placements. The files
are `base.json` (original bytes), `recipe.json` (normalized authoring JSON),
`project.json` (materialized editable state), `map.pugc`, `map.pugc.json`,
`report.json`, and `checks.json` only when checks exist. The saved recipe,
not the materialized project, is the basis of a child. Independent
verification can use the saved `checks.json`.

Candidate identity is SHA-256 of compact ASCII JSON with recursively sorted
keys representing the schema, parent, sealed file hashes except
`report.json`, resource hashes and which resources were used, allowed IDs,
disposition, and relative operation origins. It excludes time of capture,
absolute locators and the derived report. The separate seal covers the
manifest including excluded locators and the report checksum. The CLI
checks metadata, exact file bytes, and absence of unrecorded files on
resume/revise. The seal detects accidental damage and unsupported manual
edits; it is not a signature or authentication of an untrusted author.

A used local mesh ZIP, island GLB or placement profile is referenced by
path and hash, not copied into the snapshot. Supply byte-identical moved
resources to `revise` using `--meshes`, `--base-level`, or `--profile`.
A changed resource returns code 5; a missing previously pinned resource
returns code 4. A diagnostic candidate cannot be converted into an accepted
one by manually changing files. To introduce previously unrecorded resource
inputs, start a new compose candidate with the explicit resources.

## Second-edit measurement

One simple update, same candidate versus explicit full native replay.
Token counts are visible stdin/stdout using public `o200k_base` splits;
stage/setup, inspection choices, reasoning, command text, and render are
not counted. Binary and receipt bytes matched in both cases.

| Placements | Resume output | Candidate patch in/out | Explicit native recipe in/out |
| --- | ---: | ---: | ---: |
| 10 | 194 | 31 / 212 | 400 / 210 |
| 1,000 | 198 | 31 / 210 | 33,725 / 216 |

The explicit replay comparison uses authored independent placement rows,
not a compressed array. A plain native patch with a base hash was 75 input
tokens here but is not equivalent to replaying the inherited checks and
making a versioned candidate. The candidate removed repeated authored
details; no throughput gain was demonstrated. This is a single warm
fixture, not a statement about real model billing or gameplay.

```sh
python tests/benchmark_candidate_revision.py
```

[Selected pair publication and client status](CANDIDATE-RELEASE.md)
