# What independent testers actually found

Two independent author sessions used an installed CLI and their own working files. A third model saw only four anonymized rendered PNGs. These are model testers, **not human opinions**. Quotations below are excerpts of their actual feedback, not scripts supplied to them.

### New author: Sol 6.2 Medium

> Я начал с пустого проекта, подобрал площадку и собрал собственную композицию, не запускал готовую галерею.

The author chose a 14 × 6.8 m dry site, measured a 3.6328125 cm terrain height range and used a new 2×3 bench layout plus four planters. They reimported the paired save and shifted only the last north-row bench. They reported three points of friction: a Chromium launcher existed but its executable did not; a valid map can fail a position check; and exporting an exact reference from an ordinary single-pixel hit required getting it from JSON.

**Response and retest:** the full capability response now says WebGL is `not_probed` and names the render doctor; the verify guide distinguishes map validity from requested checks; the exact same pixel at (790, 475) now writes a guarded ref directly. In build .2, a stale map and a terrain hit did not overwrite the reference. The corrected wheel reproduced both map pairs and all six original frames byte-for-byte on the same browser. Exact native results required retaining numeric JSON spelling.

### Handoff recipient: Luna 6 Medium

> I initially tried the nonexistent `pugc project --help` (it failed and listed the valid commands); that was my mistake.

> Normal `pick --visible` worked and identified the target by exact ID.

The recipient received only the original map+companion, its small asset bundle and view specification, plus the documented wheel and canonical island. They used the import, catalogue, positions and rendered views to distinguish the southwest entrance planter; they did not use the first author's editing script. A dry run and the edit both named a single translation. A separately attempted stale edit returned `revision_conflict` and left the project unchanged. Their clean-environment dependency attempt ran into a package-index timeout, so their final renderer used already available dependencies and a checked explicit Chromium. A separate clean venv and the first author's clean installation both passed. The guide now gives a copyable map→import→pick→inspect path. For partial views use paging; `--point` requires an index that actually has the depth channel.

### Visual reviewer: Terra 6.1 Low, no source files or labels

> На плане A→B нижняя правая скамейка сдвигается влево примерно на 70 пикселей, к центру изображения; остальные заметные объекты выглядят неподвижными.

The anonymized plan was intentionally ordered **edited → original**. The actual reverse displacement was 71 pixels left. At eye level the far bench was much harder to distinguish; the reviewer also noted foreground cropping and visible block-like terrain texture seams. Nothing in this review establishes in-game collision or image quality relative to the PUBG client.

### Integration work prompted by real interactions

- Preserve template provenance after shared automatic camera framing; protect inherited variant targets during bounded repair, including dry runs.
- Resolve genuinely local attachment coordinates for scatter footprint tests. Moving an attached child independently in world Z is expressly rejected when that would break the joint.
- Pin a newly required local resource in the child revision without permitting substitutions for previously locked bytes; reject unrelated overrides.
- Report structural recipe problems before touching palette/mesh resources. Keep complete CLI registrations, paged selections, reports and output-file protections.
- `repeat-route` now has the same successful exit status in human and machine mode. Pixel reference output is atomic and refuses existing files, wrong maps or frames, misses and ambiguous panels.
