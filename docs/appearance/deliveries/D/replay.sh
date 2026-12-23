#!/usr/bin/env bash
# Usage: PYTHONPATH=PATH_TO_TOOLKIT PYTHON_BIN=python bash replay.sh PUBLIC_D_PACKET STOCK_DIR NEW_OUTPUT [CHROMIUM]
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
packet="$(realpath "$1")"; assets="$(realpath "$2")"; out="$(realpath -m "$3")"
browser="${4:-}"; py="${PYTHON_BIN:-python}"
mesh="$assets/ugc_meshes_all.zip"; textures="$assets/PUGC_Textures_Ready.zip"; island="$assets/mod_main_level.glb"
base_hash=46f49ff3b48fbe8a37e782299e335f35f3e18e7235d5186077619eb0eb917ec6
pair_hash=c685fa4978da9fba63e3f7bfb705673616f3d5900d83020187d85c89bdb8fd4d
digest() { printf '%s  %s\n' "$1" "$2" | sha256sum -c -; }
digest fd0354e746b0f51c0479f4e9629277fd3e3abd6f4f90cff87aaf30346138e7a2 "$mesh"
digest 9e282ec3eb9ac9d4935430d7c0b00c7990dce10dd232bf002e89a2736088a196 "$textures"
digest e72dbad55c8c1499ad899b9e50707a0c657952c60024b94a21043fd15d7540dd "$island"
digest 4b4ca85f79a7423f00ef3b7ab09432ae4f9ca00ef2ee17e11469a3efab53544c "$packet/reference.obj"
digest e4b9a1402989b291896ad97801581c231c2d13496296f8931b85fdfd971e7dfa "$packet/reference.glb"
digest f6ea6e2b772e5175be1e729e4191965b07cbebc02daf492459bcc64a4c9179da "$packet/cameras.json"
mkdir "$out"
mkdir "$out/stock"
ugc() { "$py" -m pugc_toolkit --json "$@"; }
for id in 12005 12025 12052 12059 12065 12066 13001 13002 13003 13004 13009 13011 16200; do
  ugc asset "$id" --meshes "$mesh" --textures "$textures" >"$out/stock/$id.json"
done
for arm in baseline appearance Herring-Court; do
  "$py" "$here/$arm.py" "$packet/reference.obj" "$base_hash" --stock "$out/stock" --out "$out/$arm.recipe.json"
  cmp "$here/$arm.recipe.json" "$out/$arm.recipe.json"
  ugc compose "$here/base.json" "$out/$arm.recipe.json" --out "$out/$arm.pugc" >"$out/$arm.build.json"
  cmp "$here/$arm.pugc" "$out/$arm.pugc"
  cmp "$here/$arm.pugc.json" "$out/$arm.pugc.json"
  ugc release-status "$out/$arm.pugc" >"$out/$arm.release.json"
  ugc validate "$out/$arm.pugc" --strict-scale >"$out/$arm.validate.json"
done
m="$out/Herring-Court.pugc"
ugc verify "$m" "$here/verify-input.json" --strict-scale --expect-pair-sha256 "$pair_hash" --meshes "$mesh" >"$out/Herring-Court.verify.json"
"$py" "$here/geometry-check.py" "$m" "$mesh" "$packet/reference.obj" >"$out/geometry-check.json"
cmp "$here/geometry-check.json" "$out/geometry-check.json"
if [[ -n "$browser" ]]; then
    common=("$packet/reference.glb" "$m" --origin-cm 51000 51000 1060 --size 690 460 --meshes "$mesh" --textures "$textures" --expect-pair-sha256 "$pair_hash")
    ugc appearance preview "${common[@]}" --chromium "$browser" --style material-check --cameras "$packet/cameras.json" --out "$out/whole" >"$out/whole.json"
    ugc appearance preview "${common[@]}" --chromium "$browser" --style material-check --cameras "$here/island-cameras.json" --base-level "$island" --out "$out/island" >"$out/island.json"
    ugc appearance preview "${common[@]}" --chromium "$browser" --style material-check --cameras "$here/close-cameras.json" --out "$out/close" >"$out/close.json"
    ugc appearance compare "${common[@]}" --cameras "$packet/cameras.json" --out "$out/unlit" >"$out/unlit.json"
fi
