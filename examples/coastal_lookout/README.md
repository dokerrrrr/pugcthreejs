# Coastal Lookout

A small PUBG UGC map on the eastern shore of the starting island. The
12 static placements form a fishing hut with a veranda, a pair of
benches facing the water, and a picnic spot between two pines.

![Textured Three.js view of Coastal Lookout](coastal-lookout.jpg)

[Download the map](coastal-lookout.pugc) and keep its
[toolkit receipt](coastal-lookout.pugc.json) alongside it. The game save
uses build version `2611.1.2`.

## Rebuild and verify

Run from the repository root with the [rendering requirements](../../README.md#installation)
and the Git LFS assets installed.

```sh
map_dir=examples/coastal_lookout
mkdir -p work/coastal-lookout

pugc --json compose "$map_dir/base.json" "$map_dir/layout.json" \
  --meshes assets/ugc_meshes_all.zip --base-level assets/mod_main_level.glb \
  --out work/coastal-lookout/coastal-lookout.pugc

pugc --json validate work/coastal-lookout/coastal-lookout.pugc

pugc --json preview work/coastal-lookout/coastal-lookout.pugc \
  --meshes assets/ugc_meshes_all.zip --textures assets/PUGC_Textures_Ready.zip \
  --base-level assets/mod_main_level.glb --style presentation \
  --render-profile "$map_dir/light.json" \
  --eye-cm 52020 44330 3090 --target-cm 54960 44130 1190 \
  --fov-deg 45 --size 1440 900 --out work/coastal-lookout/coastal-lookout.png
```

The layout checks an open approach and a one-metre-wide route from
the clearing onto the veranda using the terrain and native meshes.
