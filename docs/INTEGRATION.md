# Integrated static-map authoring review

**Newer stacked review:** [build .3 download, smoke test and independent evidence](ULTRA.ru.md). The instructions below describe the unchanged PR #72 baseline.

**One installable candidate:** `1.1.0+staticreview.2` on `integration/static-authoring-review`. The 28 pinned input PRs [#44–71](integration/sources.json) are combined on this branch, not merged to main. [Инструкция по-русски](INTEGRATION.ru.md) · [Independent author feedback](integration/FEEDBACK.md) · [Machine-readable results](integration/results.json).

![One native promenade, with independently verified edits to a bench and a planter](integration/promenade-overview.webp)

## Install the exact tested wheel without merging

Use a new directory, Python 3.11+ and Git LFS. This repository supplies the native meshes, island and textures; the wheel does not contain the large LFS assets. The shell below does not modify an existing clone.

```sh
GIT_LFS_SKIP_SMUDGE=1 git clone --single-branch --branch integration/static-authoring-review https://github.com/dokerrrrr/pugcthreejs.git pugc-static-review
cd pugc-static-review
git lfs install --local
git lfs pull
export PUGCTHREEJS_ASSET_DIR="$PWD/assets"
python -m venv .venv
. .venv/bin/activate
(cd docs/integration/downloads && sha256sum -c SHA256SUMS)
python -m pip install "./docs/integration/downloads/pubg_ugc_toolkit-1.1.0+staticreview.2-py3-none-any.whl[render,scatter]"
pugc --version
pugc --json capabilities
```

[Download the wheel](integration/downloads/pubg_ugc_toolkit-1.1.0%2Bstaticreview.2-py3-none-any.whl), **845,358 bytes**, SHA-256 `e76538d7121a44838559b4728dc774c358dbf767ee1a8a8f43eb8c12bfa112a6`. If you prefer source, install `".[render,scatter]"` instead. The bundled renderer does not require npm. The clean venv passed `pip check`. A second source build reproduced the complete wheel byte-for-byte, and all 102 packaged runtime files match this checkout (`python tools/check_static_review_dist.py`). The CLI alone, without extras or browser, can pick from the included full-size PNG and companion index.

To produce new images:

```sh
python -m playwright install chromium
pugc --json doctor --render --offline
```

If you already have a compatible Chromium, pass `--chromium /path/to/executable` to `doctor --render` and render commands. A Chromium command found on PATH is not proof that the browser or WebGL starts. FFmpeg is optional for still images and required for MP4. The original [installation guide](../README.md#installation) covers equipment and extras.

## Actually run the two orders

```sh
python examples/island_review/replay.py --assets "$PUGCTHREEJS_ASSET_DIR" --out work/promenade
# In a different, new output directory, also render all nine images:
python examples/island_review/replay.py --assets "$PUGCTHREEJS_ASSET_DIR" --out work/promenade-views --render
```

The command exercises your **installed CLI**. It rebuilds a promenade from its authored layout, reopens it and finishes two separate customer orders from the same original. It verifies all three map/companion pairs byte-for-byte, checks the entire decoded game state, and runs a deliberate wrong-position test. It refuses an existing destination. [Use the original screenshot to pick the bench without rendering](../examples/island_review/README.md).

| Static task | Measured result |
|---|---|
| Build a quiet island promenade | Six benches, four planters, a 13 m by 1.8 m walkway and 2 m clearance; 12/12 configured checks. Independent triangle/mesh measurement sampled 689 ground points. |
| Move the northeast bench | Only `bench-n-2`, X +100 cm; nine other records and game settings unchanged. Plan-view displacement: 71 pixels. Fresh RC2 produced byte-identical map, companion and six before/after frames versus the first build on the same renderer. |
| Recipient finds and moves the southwest planter | `planter-s-0`, X −60 cm; nine other records, order and game settings unchanged. A stale revision was refused without changing the project. |
| Compare a separate shoreline gallery | The installed wheel accepted A/B/C (26/30/27 records) and rejected deliberately blocked D. After transferring B, moving its bench 75 cm and undoing the move recovered the original map **and** companion byte-for-byte. |

**Regression coverage:** 245 unit/integration tests passed; 5 optional tests skipped (3 need an external reference JavaScript codec, 2 need Blender source comparison fixtures). The original renderer bundle also passed its npm build check. A separate historic compatibility replay rebuilt 55/55 native map/companion pairs: 30 from recorded recipes and 25 from normalized projects. These are replays, not 55 new authors. [Detailed checks and file hashes](integration/results.json).

**Limits.** Real Chromium and native map readback were exercised, not the PUBG PC client, its collisions or its save/reimport. A map reported as structurally valid can still fail requested design checks; require command exit 0 and all requested checks to pass. `awaiting_pubg_pc` is not an in-game result. Keep the author's exact JSON number representation when predicting a byte hash: `50370` and `50370.0` are the same coordinate, not the same serialized bytes. RGB images can vary with browser/hardware; do not use a thumbnail as a pick image. These tests do not establish a universal authoring-speed or model-cost advantage.

The [component review index](ISSUE-REVIEW.md) describes the original separate PRs. The [wheel-source revision](https://github.com/dokerrrrr/pugcthreejs/commit/5352147131bf35d9770b64ed6f4d4d99f6c33956) is pinned independently of added docs and sample assets.
