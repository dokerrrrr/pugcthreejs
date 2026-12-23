# Publish the checked pair, not just a binary hash

A candidate is a frozen authoring snapshot; reading it is not permission to overwrite
a different local map. First use `resume` to inspect the candidate you want. Use a
destination outside it:

```sh
pugc --json publish work/b --expect-candidate-sha256 FULL_CANDIDATE_SHA \
  --expect-existing-pair-sha256 absent --out final.pugc
pugc --json release-status final.pugc
```

If you choose to replace an **existing** pair, first inspect both of its current
digests with `release-status`. Pass the returned full **pair_sha256** to
`--expect-existing-pair-sha256`; the map SHA alone does not approve changes
to a different receipt. An identical pair can be republished idempotently.
If the state changes, a stale observation is rejected. No blind overwrite
is available for mixed or half-missing pairs.

`publish` rechecks candidate integrity, locks the source project and destination,
recompiles the saved recipe against the live source and recorded resources, reruns
the saved checks and compares **both exact output byte hashes**. It uses the
Toolkit's normal staged two-file transaction. A rejected candidate, stale source,
different receipt/conditions, or unavailable required resource does not release
a new version. A relocated source needs `--base` pointing to an independent
file with the original source bytes; the snapshot's own copy is not enough.
Resources can be relocated with `--profile`, `--meshes`, `--base-level` only
when their digests match. The immutable candidate files are never an output.

Statuses are deliberately separate:

- `release-status`: `observed` means that both files exist and the receipt names the
  observed map bytes. It **does not** mean fresh native verification or client
  acceptance. It does not edit the pair.
- `publish`: `native_status=recompiled_and_checked` and `publication=published`
  mean the selected local pair passed the native checks. With no requested checks,
  `checks_count=0` is explicit. `client_status=awaiting_pubg_pc` is not a game pass.
- To establish client acceptance, a human on an authorized PUBG PC installation
  must load and inspect the specific map, save a separate copy, record its build
  and compare the resulting native data. This CLI cannot perform or attest that action.

## Transfer the exact pair to another author

An ordinary change to an assembly, role or placement ID can change only the
companion JSON; the game file can remain byte-identical. A map SHA cannot
distinguish these editable handoffs. Give the recipient the two files and
the full `pair_sha256` from the author's `release-status`; the recipient
must compare with this independently communicated digest, not silently
accept their own local observation.

```sh
pugc --json release-status final.pugc
pugc --json import final.pugc received.json --expect-pair-sha256 FULL_PAIR_SHA
pugc --agent verify final.pugc checks.json --expect-pair-sha256 FULL_PAIR_SHA
pugc --agent validate final.pugc --expect-pair-sha256 FULL_PAIR_SHA
```

All three reads report `pugc_sha256`, `receipt_sha256` and `pair_sha256`
from the exact bytes consumed. `pair_revision_conflict` (exit 5) means
either file differs from the selected pair; do not edit the project or
claim verification on that revision. A missing companion is refused when
a pair SHA is required (exit 4). A receipt deliberately reformatted into
equivalent JSON also differs in exact bytes. An explicit `--receipt`
can identify a relocated companion; location is not part of the digest.
Without a pin, existing unpaired imports still work and the two companion
identity fields are null. `--ignore-receipt` cannot be combined with a
pair pin. This protects selected input identity, not the checks file,
geometry resources, provenance authenticity or PUBG client acceptance.
