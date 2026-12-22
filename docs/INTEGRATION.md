# Static-authoring integration review

Review branch: `integration/static-authoring-review`. It combines the static authoring changes from the [28 pinned pull requests](integration/sources.json), based on [main feb73a5](https://github.com/dokerrrrr/pugcthreejs/commit/feb73a573a252ffefa1b386964ec3141d5f21356). The original PRs and issues remain open. The earlier [component review index](ISSUE-REVIEW.md) describes the separate input branches; it is not the integration acceptance report.

## Install without merging

In a new directory, with Python 3.11+ and Git LFS installed:

```sh
GIT_LFS_SKIP_SMUDGE=1 git clone --single-branch --branch integration/static-authoring-review https://github.com/dokerrrrr/pugcthreejs.git pugc-static-review
cd pugc-static-review
git lfs install --local
git lfs pull
export PUGCTHREEJS_ASSET_DIR="$PWD/assets"
python -m venv .venv
. .venv/bin/activate
python -m pip install ".[render,scatter]"
python -m playwright install chromium
pugc --version
pugc --json doctor --all
pugc --json capabilities
```

The expected review version is `1.1.0+staticreview.2`; plain `1.1.0` is a different build. The checked-in wheel renderer works without running npm. Use [geometry only](../README.md#installation) or no extras for core JSON workflows; the visual and terrain workflows in this document require the fuller install. An already installed Chromium can be selected explicitly via `--chromium /path/to/chromium` on supported commands. Releases/installation never require a merge into main. Keep the LFS resources on disk; by design the Python wheel does not bundle the meshes, island or textures.

## Scope

This branch only authors static map content. The local renderer and native map checks are separate from a real PUBG PC round trip. Do not treat an `awaiting_pubg_pc` result as in-game acceptance.
