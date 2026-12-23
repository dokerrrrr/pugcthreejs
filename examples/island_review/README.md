# Try a real island handoff

This is an independently authored ten-prop civic scene on the native island, not a synthetic mesh fixture. All coordinates are centimetres; +Z is up. No GitHub branch checkout or writes to main are performed by the script. [Install the tested build first](../../docs/INTEGRATION.md).

- [Original map](reference/before.pugc) and [its companion](reference/before.pugc.json).
- [A bench +100 cm X](reference/bench-edit.pugc) and [its companion](reference/bench-edit.pugc.json).
- [A planter −60 cm X](reference/handoff-edit.pugc) and [its companion](reference/handoff-edit.pugc.json). This is a second branch from the **original**, not a cumulative edit.

**Make and check all three maps:** from the checkout root, run
`python examples/island_review/replay.py --assets "$PUGCTHREEJS_ASSET_DIR" --out work/my-first-run`.
It uses your installed `pugc`, not Python imports from the checkout. For another interpreter environment, give an absolute `--pugc /path/to/pugc`. Use `--render` in a fresh destination for plan, diagonal and eye-level frames of each scene. A deliberately false location check must return exit 2; “map valid” is only a native format result.

**Find the moved bench in the original image, without a browser, geometry libraries or new rendering:** run from the root. Use a fresh directory; the reference file will not be overwritten.

```sh
mkdir work-promenade-pick
REF=examples/island_review/reference
pugc --json pick "$REF/before-plan.pick" --frame "$REF/before-plan.png" --map "$REF/before.pugc" \
  --pixel 790 475 --source-ref-out work-promenade-pick/bench-ref.json
pugc --json import "$REF/before.pugc" work-promenade-pick/project.json
pugc --agent inspect work-promenade-pick/project.json --source-ref work-promenade-pick/bench-ref.json
```

The final answer identifies `bench-n-2`, saved map record 5. Use the [full-size unmodified 1024×640 PNG](reference/before-plan.png) with its [original pick index](reference/before-plan.pick). A screenshot of the documentation, the multi-panel overview and resized or re-encoded images are not accepted for picking.
