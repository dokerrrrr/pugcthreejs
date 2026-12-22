# Scene IR v1: address a placement without rebuilding its surroundings

A scene is a projection of a **particular editable schema-2 project**. The project's
original bytes, not the projection, are the source of truth. A patch can change
only the transform of a named static prop. It cannot create a gameplay device,
change settings, insert, remove, reorder or rename placements, or publish a map.

```sh
pugc --json init base.json --name Gallery
pugc --json place base.json gallery/2/right 12005 --at-cm 50000 51000 1200 --assembly Gallery
pugc --json scene-ir read base.json --out scene.json
python - <<'PY'
import json
from pathlib import Path
scene = json.loads(Path("scene.json").read_bytes())
row = next(p for p in scene["placements"] if p["key"] == "gallery/2/right")
x, y, z = row["at_cm"]
patch = {"schema": "pugc-scene-patch/1", "base_sha256": scene["project_sha256"],
         "coordinate_space": "game-xyz-cm",
         "changes": [{"key": row["key"], "source_ref": row["source_ref"],
                      "set": {"at_cm": [x, y + 75, z]}}]}
Path("patch.json").write_text(json.dumps(patch), encoding="utf-8")
PY
pugc --json scene-ir lower base.json scene.json patch.json --out revised.json
pugc --json inspect revised.json --id gallery/2/right
```

**References.** `key` is the author's stable key, `placement_id` is its Toolkit
instance identifier, `asset_ref.objectId` selects a model (many rows may share it).
In v1 the two string identifiers intentionally have the same spelling: assign
a semantic ID such as `gallery/2/right` in the authoring program if it must
survive a change of gallery length. Imported records also carry the original
`{pugc_sha256, record_index}` from the Toolkit importer; supply it unchanged
in the patch. With a verified receipt, names are retained; with no receipt,
`import-0000` etc. identify only this import, not a similar future map.
Use `pugc import` before reading an existing map. Old imports without confirmed
hash/index are rejected; re-import them rather than matching by model or XYZ.

**Transforms.** `at_cm` is the native pivot in game XYZ centimetres (Z up),
`rotation_xyzw` the complete native quaternion, `scale` local dimensionless XYZ.
Scale applies before rotation and translation; yaw +90° maps +X to +Y. Choosing
`at_cm` changes no other component, including unknown nested fields inside the
original transform. Meters, view coordinates and unknown fields in patches
are not inferred. `readonly_reason` marks an approved road, opaque instance,
unknown asset or nonstatic device. Observing it does not authorize editing it.

**Consistency.** Lowering re-projects and compares the complete scene against
the SHA-bound base and bundled placement profile, resolves each target exactly
once, changes only named components and runs the normal Toolkit project and
budget validation. A missing/stale/foreign ref, duplicate source index or target,
unknown unit or version fails before replacing the destination. An empty patch
preserves even non-canonical whitespace in the source project. Neither the input
project/map nor its receipt may be used as output. IR-only data does not enter
the game payload or receipt. A successful lower produces a *project*, not a
published map or proof of client acceptance; ordinary compose/build/verify
remain responsible for their respective checks. Mesh coverage is not measured here.

**Versioning and rollback.** These strings are IR versions, not the project's
schema number or the game build. Get standalone schemas with `pugc schema scene-ir`
and `pugc schema scene-ir-patch`. No implicit migration. For a newer/different
base, read a new scene and reconsider the addressed change. To undo, continue
from the unmodified base. Multiple patches for one base do not silently stack.

## Replay local corrections on another generated size (#38)

Keep the **uncorrected** author outputs, the journal and the revised result in
separate files. For example, capture the exact revisions printed by
`pugc --json inspect gallery7.json` and `pugc --json inspect gallery11.json`.
This journal applies +30 cm in world X to only the existing right post in bay 2:

```json
{"schema":"pugc-overrides/1","coordinate_space":"game-xyz-cm","origin_sha256":"<full SHA of gallery7.json>",
 "operations":[{"id":"move-right","keys":["gallery/2/right"],"delta_cm":[30,0,0]}]}
```

```sh
pugc --json scene-ir read gallery11.json --out scene11.json
pugc --json scene-ir replay gallery7.json gallery11.json overrides.json \
  --expect-target-sha256 FULL_TARGET_PROJECT_SHA --out patch11.json
pugc --json scene-ir lower gallery11.json scene11.json patch11.json --out revised11.json
```

The target digest is an explicit choice of generated variant; the journal is
pinned to its unmodified origin. To turn one correction off, add
`--skip move-right` to **replay**; an empty patch lowers to the target's exact bytes.
Both generated source files and any other variant stay untouched.

Each entry has a unique `id`, a fixed nonempty list of semantic `keys`, and
either `delta_cm:[x,y,z]` (world XYZ cm) or `yaw_delta_deg:17` (world +Z,
composed with the complete existing quaternion). Never re-select a group
by role on the new size: newly added keys are not members of the old group.
Disjoint fields can be changed successively (rotate one bench, then shift
all listed benches). Two corrections to the same field in the same target
require an explicit dependency, e.g. `"after":["first-shift"]`; disabling a
required predecessor is an error. Unknown extras and disabled names fail.

Replay verifies model, assembly/zone/role, source reference and read-only flags.
The field being edited must still match its original *uncorrected* value; other
fields may change. Thus reusing an already shifted target cannot quietly apply
the shift a second time. Missing/duplicated keys, changed fields or identity,
stale target SHA and over-budget results do not replace prior output. A map
re-imported without a receipt is not a stable generated family. This version
does not perform rename matching or automatic rebase of externally modified
fields: inspect those and write a new journal against the intended baseline.
Limit: 10,000 operations and 50,000 explicit key visits per journal. A replay
writes a reviewed ordinary IR patch, not a published map, and makes no
statement about the client's collisions or appearance.
