# Role palette and pinned native choices

`pugc palette` ranks **static props** for named roles. It reuses catalog
terms and the native shape fitter, but intentionally does not change strict
`search` behavior. Describe only hard requirements in `shape_cm`,
`tolerance_cm`, `scale_range` and `max_weight`; material terms are soft
preferences.

```json
{"schema":1,"limit_per_role":3,"roles":[
  {"id":"deck","query":"деревянный причал","prefer":["wood"],"copies":1},
  {"id":"post","query":"колонна","max_weight":1,"copies":8},
  {"id":"beam","shape_cm":[330,60,45],"scale_range":[0.75,1.5],"tolerance_cm":2}
]}
```

```sh
pugc --json palette brief.json --meshes "$MESHES" --project base.json \
  --out kit.json --sheet kit.png
```

For a role with `shape_cm`, use `"mode":"form"` to search across prop names,
`"mode":"literal"` to keep the category constraint, or `"mode":"auto"` to compare
a direct match with a physical alternative. A single beam or pillar term with
dimensions defaults to auto. Other terms default to literal. A numeric ID
remains pinned. The legacy palette resizes only with `scale_range`.
For automatic local XYZ scale search, measured colours, openings, visible patches,
similar objects or unnamed image comparisons see [atlas](PROP_ATLAS.ru.md).

A role receives up to three proposals, not three invented matches. Russian
and English forms for dock/deck, pillar/column/post, bench and beam are
recognized. Unmatched adjectives are retained separately; if nothing
remains, the command asks for a type, shape or numeric ID. Incompatible
types in one role are a hard intersection. Similar native front/side
vertex signatures are suppressed among the shown candidates; these are
coarse silhouette comparisons, not a classifier of artistic quality.

Stdout lists compact slot rows in the order given by `data.columns`.
The JSON file records signed bounds, shape orientation and scale, size
source, the profile and input revisions, and appearance evidence. A
material term in a catalog name or component is only a textual hint, not
observed color, texture or material quality. The optional local PNG uses
actual oriented render mesh silhouettes in front and side at one common
physical scale with a floor and pivot indicator; it is intentionally
untextured. It does not need Chromium. Without a mesh ZIP the candidates
are provisional, and the sheet labels missing native evidence. With a
reduced ZIP, known unavailable candidates are excluded instead of shown
as exact.

If `--project` is provided, role copy counts are checked against actual
profile budgets and its exact revision. A slot is evaluated on its own
copies at search time; combine choices only in `compose`, which checks
the whole built map and all normal budget rules. For example a full
SmallHouse budget excludes its classified props even if their names suggest
decks. Without a project, budget remaining is explicitly unknown.

## Freeze and apply an exact slot

Pass the output file plus the **file SHA** returned as `palette_sha256`
(not the content `palette_id`). This gives a reproducible selection even
when later search rankings change. In this example the SHA placeholders
stand for the full 64-character values:

```json
{"schema":1,"base_sha256":"BASE_SHA","palette_sha256":"KIT_SHA","operations":[
  {"op":"add","id":"cap","fields":{"fit_ref":"beam/0","assembly":"Gallery","at_cm":[50000,51000,1500]}}
]}
```

```sh
pugc --json compose base.json scene.json --palette kit.json --meshes "$MESHES"
```

`fit_ref` is supported for `add`, `array`, and local parts in compose.
When the native-joint compiler is available, an `attach` can also select
the child asset this way, leaving translation to that solver. A span
solves its own rotation and cannot use a pre-rotated slot. A direct
`objectId` without a palette works as before. Do not give a slot plus
an explicit object, rotation or scale: contradictory sources of truth are
rejected. Before lowering, the compiler checks the exact palette,
profile, project when applicable, and mesh snapshot; it also remeasures
both native and oriented bounds. Publication checks the same snapshot
again. Only actual static objects from the current profile can be placed
this way. The compose response records which slot expanded to which
fields; the resulting saved poses equal explicit placements.

The text-only ranking and exact pose are reproducible. Textured
comparison, retained palette choices in a separate draft system, and
artistic judging are separate scope.
