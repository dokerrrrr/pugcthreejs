#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?Specify output directory}
out=$(mkdir -p "$out"; cd "$out"; pwd)
[ "$out" != "$here" ] || { echo "Choose an output directory other than the frozen bundle" >&2; exit 2; }
pugc=${PUGC:-pugc}
meshes="${PUGCTHREEJS_ASSET_DIR:?Set PUGCTHREEJS_ASSET_DIR}/ugc_meshes_all.zip"
test -s "$meshes"
for variant in baseline Tide-Loom; do
  want=$(awk -v file="$variant.pugc" '$2==file{print $1}' "$here/SHA256SUMS")
  test -n "$want"
  "$pugc" --json compose "$here/base.json" "$here/$variant.recipe.json" \
     --meshes "$meshes" --out "$out/$variant.pugc" --expect-pugc-sha256 "$want" > "$out/$variant.compose.json"
  "$pugc" --json validate "$out/$variant.pugc" > "$out/$variant.validate.json"
  "$pugc" --json release-status "$out/$variant.pugc" > "$out/$variant.status.json"
  cmp "$here/$variant.pugc" "$out/$variant.pugc"
  cmp "$here/$variant.pugc.json" "$out/$variant.pugc.json"
done
