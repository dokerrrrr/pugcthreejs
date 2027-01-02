# PUGC Three.js Toolkit

[Каталог открытых нижних поверхностей](docs/UNDERSIDES.ru.md): где лучше не ставить модель над игроком и как читать предупреждение в карточке.

**Создаёте карту? [Начните здесь](creator/START.ru.md)** · [Скачать авторский комплект (ZIP)](creator/Map-Creator.zip) · [установить готовый wheel](docs/sectors/downloads/pubg_ugc_toolkit-1.3.0%2Bsector.17.5-py3-none-any.whl). Это путь для автора и другого ИИ: свой проект, правка готовой карты или ремейк по 3D и текстурам. Исходники инструмента, npm и история экспериментов для этого не нужны.

**Оригинальная карта ≠ карта на острове.** [Идеи, концепт-арты и прототипирование одним/двумя агентами](creator/ORIGINAL-MAPS.ru.md). Сначала выберите основание: собственный грунт, штатный рельеф или самостоятельный уровень над островом. Обычный `init` не выбирает его за автора. `ground-mode` показывает или меняет авторский выбор без изменения игрового мира.

**Проверить щели только в игровой зоне:** [scan-gaps, настройка границы и доказательства](docs/SCAN_GAPS.ru.md).

**В .17.2 можно утапливать детали друг в друга.** Попробуйте оставить снаружи только обод покрышки командой `pugc --agent atlas show 16087 --side +x --expose-cm 6 --backroom-cm 25`. [Как задать глубину и проверить проход](docs/PROP_ATLAS.ru.md#embedding).

**Версия .17** добавляет [атлас 698 штатных моделей](docs/PROP_ATLAS.ru.md). Ищите предмет по названию или подбирайте детали по форме, видимой поверхности и размерам после масштабирования. Для сравнения попробуйте `pugc --agent atlas find балка --size-cm 300 56 56 --tolerance-cm 10`.

**.16: для 3D-референсов нет автоматической расстановки.** BSP, OBJ, GLB, NAV и фотографии служат исходником для вида, размеров и проверки. Начиная с `reference visual-start`, автор выбирает каждый штатный объект и его позу. `visual-init` открывает пустой ручной проект или сохраняет указанный автором готовый состав. Нативные варианты сравниваются в тех же камерах. [Точный формат решений, команды и границы](creator/START.ru.md).

Create, edit and verify static PUBG UGC maps using native prop IDs. New project: `pugc init`; saved map: `pugc import`; external textured model: [creator workflow](creator/START.ru.md). Deliver the saved map and companion together. Desktop evidence does not establish PUBG client compatibility.

[Испытание игровой зоны A на исходном Dust II: бюджет, независимый Sol, ограничения](docs/sectors/README.ru.md).

[Две проверенные карты и парные кадры](creator/review/README.ru.md).

**Further reading:** [texture workflow and downloads](docs/appearance/README.ru.md) · [geometry and input formats](docs/reference-geometry/README.ru.md) · [paired views](docs/appearance/deliveries/GALLERY.md) · [combined integration build](docs/INTEGRATION.md) · [original Toolkit 1.0.1](https://github.com/sashakykyshka17-pixel/test-private-repository/tree/a660066f7133edaea76805338c05bec4d72cfd5b). The following setup is for working from the source checkout.

## Installation

Python 3.11 or later and OpenSSL are required. Building the browser renderer
from source requires Node.js 22 or later. The wheel includes the compiled renderer.
Install the toolkit in its own virtual environment if you use other PUGC toolkits.
The meshes, textures, and starting island are stored in this repository with
Git LFS. After cloning, download them and point the installed toolkit to them:

```sh
git lfs install --local
git lfs pull
export PUGCTHREEJS_ASSET_DIR="$PWD/assets"
```

Run these commands from the repository root. The asset archives are about
656 MiB together; the island adds about 11 MiB. A wheel does not contain
these large files, so keep the checkout and set `PUGCTHREEJS_ASSET_DIR` when
using it. To reuse files from an earlier installation, set that variable to
their directory. The toolkit still accepts `PUGC_ASSET_DIR` as a fallback.
`pugc --json doctor --all` checks the local packs, island, dependencies, and
WebGL. If LFS already downloaded a file but left a pointer in `assets/`,
follow the local checkout command shown in the diagnostic.

```sh
npm --prefix web ci
npm --prefix web run build
python -m pip install '.[render]'
python -m playwright install chromium
```

To use an existing Chromium binary with rendering commands, pass
`--chromium /path/to/chromium`. A basic installation with
`python -m pip install .` supports the core commands. Selective asset
extraction and measurements use `.[geometry]`. MP4 output requires FFmpeg
with libx264. `pugc --json doctor --render` launches Chromium through
Playwright and checks WebGL 2. To test a system browser, specify its path.

```sh
pugc --json doctor --chromium /usr/bin/chromium
```

## Build and verify your first map

The terrain/road examples below intentionally use the native island. They are not the default design for an original level; for independent ground use the [original workflow](creator/ORIGINAL-MAPS.ru.md).

```sh
mkdir -p "$PWD/work"
pugc fetch-pack small --out "$PWD/work/route-meshes.zip"
pugc --json doctor --mode small --cache-dir "$PWD/work" --island
python examples/ugc_route/demo.py gate --work "$PWD/work/gate" --meshes "$PWD/work/route-meshes.zip"
python examples/ugc_route/demo.py tower --work "$PWD/work/tower" --meshes "$PWD/work/route-meshes.zip"
```

The gate directory will contain `gate.pugc`, `gate.pugc.json`,
`measurement.json`, `gate.png`, and `trace.json`. The tower correction
demo writes the corrected map and sidecar, paired frames from the
`Approach` and `Alongside` cameras, and comparison reports. Add
`--no-render` to run without Chromium.

The checked-out assets include `mod_main_level.glb` and the full mesh archive.
The command above extracts the nine tutorial meshes to `work/route-meshes.zip`.
The source checkout's `work/` directory is ignored by Git.
An island cache in `$XDG_CACHE_HOME/pugcthreejs`
or `~/.cache/pugcthreejs` also works. Use `--base-level` to select a
specific GLB. `fetch-pack small` can also extract the nine required
meshes from `ugc_meshes_all.zip` in that directory or a ZIP specified
with `--archive`. The Toolkit verifies the island and mesh checksums.

## Agent CLI

### Make a layout from one request

This example builds two rows of five columns using the base installation
and OpenSSL. Run it in an empty working directory. Positions and offsets
are game XYZ centimetres, with Z up.

```python
import json
from pathlib import Path
import subprocess

base = json.loads(subprocess.check_output(
    ["pugc", "--json", "init", "base.json", "--name", "Colonnade"]
))["data"]
recipe = {
    "schema": 1, "base_sha256": base["project_sha256"],
    "operations": [{
        "op": "array", "id": "post",
        "fields": {"objectId": 12005, "assembly": "Colonnade", "at_cm": [50000, 51000, 1200]},
        "axes": [{"count": 2, "step_cm": [0, 600, 0]}, {"count": 5, "step_cm": [200, 0, 0]}]
    }],
    "checks": [{"id": "last-pivot", "type": "position", "instance": "post-1-4",
                "expected_cm": [50800, 51600, 1200], "tolerance_cm": 0}]
}
Path("layout.json").write_text(json.dumps(recipe, indent=2), encoding="utf-8")
```

```sh
pugc --json compose base.json layout.json
pugc --json compose base.json layout.json --out colonnade.pugc
```

Both calls encode and reopen the map. For a revision with the same inputs,
their `data.pugc_sha256` values match. Edit the recipe and rerun it to
try another arrangement. For a base made with `pugc import`, use
`inspect --list --limit 20` to discover its placement IDs.

With the geometry extra and native meshes, add `"support": "terrain"`
to the array to seat each column on the island. Use `gap` and `bounds`
checks to test the space between mesh faces and the size of the assembly.
The checks run before the output files are replaced.

`pugc schema compose` prints the standalone request schema. An agent can
send a request on standard input with `pugc --json compose base.json -`.
[Recipe and response contract](docs/API.md#compose-a-layout)

### Individual commands

```sh
pugc --json capabilities
pugc init project.json --name "New Map"
pugc --json search wall --dimensions .6 .6 3 --tolerance .35 --max-weight 1 --limit 8
pugc --json search --shape 3 .56 .56 --tolerance .2 --limit 8
pugc --json search --shape 3.3 .60 .45 --scale-range .75 1.5 --tolerance .02 --meshes /path/to/route-meshes.zip
pugc place project.json gate-a 12005 --at-cm 50600 51000 0 --yaw-deg 0 --assembly Gate
pugc --json inspect project.json --id gate-a
pugc --json edit project.json request.json --dry-run --meshes /path/to/route-meshes.zip
pugc --json edit project.json request.json --meshes /path/to/route-meshes.zip
pugc build project.json map.pugc
pugc --json validate map.pugc
pugc --json measure-gap map.pugc gate-a gate-b --expected-cm 600 --support terrain --meshes /path/to/route-meshes.zip
```

Use `pugc --json verify map.pugc checks.json --meshes /path/to/route-meshes.zip`
to check several requirements against the saved map in one run. See the
[checks file format](docs/API.md#verify-a-saved-map).

Schema 2 projects and receipts use `coordinate_space: game-xyz-cm`.
`pugc import` preserves game-record order and accepts a 1.x or 2.x receipt
or no receipt. `pugc migrate old.json project.json` upgrades an older
project and preserves the coordinate system of its annotations. Validate
a project before building with `pugc --json validate --project project.json`.
Road placement operations account for snapshots from `approve-road`.

[Operation contract and example responses](docs/API.md) · [Three.js scene manifest](docs/SCENE.md)

## Client save version

New projects use `buildVersion` `2611.1.2`. If a newer client save uses a different version, pass the path to any compatible v3 map.

```sh
pugc init project.json --name "New Map" --version-from latest.pugc
pugc build project.json map.pugc
```

`--version-from` copies only `buildVersion`. The project stores it in its JSON. For an existing project, `pugc build project.json map.pugc --version-from latest.pugc` sets the version for that export. A normal import and build preserve the source map's version. To copy game settings and owner metadata, initialize the project with `--template` and a save from your client.

Each v3 map derives its key from the length and checksum of its payload. The build version lives inside that payload. A client change to the container format or encryption requires a codec update.

Validation warns when positive scales fall outside the authoring profile. `pugc validate map.pugc --strict-scale` treats those limits as errors.

Validation and build enforce 1,100 devices per map and a combined limit of 100 actions across all outgoing triggers of each device instance.

## Map assets

The full asset pack is in `assets/` after `git lfs pull`. Check it with
`pugc --json doctor --mode full --cache-dir "$PUGCTHREEJS_ASSET_DIR" --island`.
With a full checkout of this repository, use
`pugc fetch-pack full --checkout DIR --cache-dir DEST` to retrieve the
mesh and texture packs into a directory outside the checkout.

```sh
pugc --json fetch-assets --project project.json --out work/map-assets.zip
pugc --json fetch-assets --ids 12005 16052 10002 --out work/selected-assets.zip
```

`fetch-assets` also accepts a saved `.pugc` through `--project` or a list
of IDs through `--ids-file`. Pass local ZIPs through `--meshes` and
`--textures`, or put `ugc_meshes_all.zip` and `PUGC_Textures_Ready.zip`
in `PUGCTHREEJS_ASSET_DIR`. The result contains meshes, textures, masks derived
from alpha channels, and a material manifest. To render it, pass it
through `--meshes` with `--mode textured`. The same ZIP can be passed
to `fetch-assets --meshes` to extract a subset of textured assets.
With the full ZIPs installed, `preview --mode textured` resolves the same
native texture aliases and alpha flags directly. Material diagnostics list
missing bindings, images, and alpha channels. Supply verified mappings with
`--bindings`. Use `fetch-assets --summary` for counts and check
`artifacts.archive` for the current output. [Asset bundle](docs/API.md#asset-bundle)

## Site and camera

```sh
pugc --json area 50555 50832 51113 51328 --map project.json \
  --meshes work/map-assets.zip --out work/site.png
pugc --json preview map.pugc --meshes work/map-assets.zip --mode textured \
  --eye-cm 49700 50500 1400 --target-cm 51000 51000 1150 --fov-deg 50 \
  --roll-deg 2 --clip-cm 10 200000 --out work/approach.png
pugc --json preview map.pugc --mode textured --focus Harbor --view approach \
  --style presentation --out work/harbor.png --contact-sheet work/views.png \
  --report work/harbor-report.json
pugc --json flythrough map.pugc --meshes work/map-assets.zip --mode textured \
  --path flight.json --size 1920 1080 --out work/flight.mp4
```

`area` takes `XMIN YMIN XMAX YMAX` in game centimeters. For a site on a
road or platform, use `--surface placements` and, if needed, `--ids`
and `--z-range-cm`. `--grid` includes heights in the JSON.
`preview --camera-file` reads camera settings from JSON. `flythrough`
uses the same camera format in each keyframe.

The installed wheel serves the same Three.js module, reconstructed from a
checked, compressed bundle. After changing the viewer, run
`npm --prefix web run build` to regenerate the package assets, then
`npm --prefix web run build -- --check` to verify they are current.

Headless captures read the rendered WebGL frame directly instead of relying
on browser screenshots. Large scenes and high resolutions can still take
longer with software WebGL. If capture fails in a flythrough, the diagnostic
reports the frame and camera time, and the existing MP4 is not replaced.

[Site and camera path formats](docs/API.md#site-and-camera) · [Acceptance results and benchmarks](docs/ACCEPTANCE.md)

## Previous version

The complete pre-1.1 source is pinned at `cbffb2b`. With Git LFS installed,
clone the saved branch to retrieve its meshes, textures and starting island.

```sh
git clone --single-branch --branch archive/before-agent-workflow-cbffb2b https://github.com/dokerrrrr/pugcthreejs.git pugcthreejs-before-1.1
```

For a ZIP download, extract the source and place the three asset downloads
in its `assets/` directory, replacing the Git LFS pointers.
[Source ZIP](https://github.com/dokerrrrr/pugcthreejs/archive/cbffb2beeadaea3757557f82d7c2f866696f474d.zip) · [Meshes](https://media.githubusercontent.com/media/dokerrrrr/pugcthreejs/cbffb2beeadaea3757557f82d7c2f866696f474d/assets/ugc_meshes_all.zip) · [Textures](https://media.githubusercontent.com/media/dokerrrrr/pugcthreejs/cbffb2beeadaea3757557f82d7c2f866696f474d/assets/PUGC_Textures_Ready.zip) · [Island](https://media.githubusercontent.com/media/dokerrrrr/pugcthreejs/cbffb2beeadaea3757557f82d7c2f866696f474d/assets/mod_main_level.glb)

The historical AI V2 comparison has an [offline corpus verifier](docs/CORPUS_V2.md).
[Compare independently resumable scene variants](docs/EXPLORE.md), with a
headless shoreline fixture and optional fixed-camera comparison overview.

For a foreign map without a receipt, start a separate authoring copy:

```sh
pugc --json import foreign.pugc work/base.json --ignore-receipt
pugc --agent inspect work/base.json --list --limit 10
pugc --agent compose work/base.json common.json --save-candidate work/common
pugc --agent explore work/common variants.json --dir work/options
```

Use the imported IDs and new revision in `common.json`. In
`variants.json`, set `"auto_camera":true` for one measured camera across the
variants; add `--render --chromium "$CHROMIUM"` to render that comparison.
Only the branch you copy is available to resume at the destination.
