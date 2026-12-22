# Сквозной рабочий процесс: «Сад с просветом»

Ниже используется **действующий CLI main**, а не [проект нового API](AI_INTERFACE.md). Пример основан на реальной цепочке: автор A создал сад, редактирующая сессия B повернула скамью, затем сдвинула обе скамьи. Базу, исходный JSON автора и доказательства можно взять из локального стенда, где они сохранились. При воспроизведении без стенда используйте таблицу ниже и свежую базу. Пример создаёт новые файлы локально, не отправляет карту в PUBG и не меняет игровые правила или устройства.

## 1. Найти детали и промерить участок

Из корня репозитория, после установки [геометрии, рендера и нативных ресурсов](../../README.md):

```sh
set -eu
export PUGCTHREEJS_ASSET_DIR="$PWD/assets"
ISLAND="$PUGCTHREEJS_ASSET_DIR/mod_main_level.glb"
MESHES="$PUGCTHREEJS_ASSET_DIR/ugc_meshes_all.zip"
TEXTURES="$PUGCTHREEJS_ASSET_DIR/PUGC_Textures_Ready.zip"
RUN="$PWD/work/garden-repro"
mkdir -p "$RUN"

pugc --json search --shape 0.53 0.53 3.11 --tolerance 0.01 \
  --meshes "$MESHES" --compact > "$RUN/search-post.json"
pugc --json search --shape 2.46 1.15 1.06 --tolerance 0.01 \
  --meshes "$MESHES" --compact > "$RUN/search-bench.json"
pugc --json area 38500 49900 41500 52100 --surface terrain \
  --offline --base-level "$ISLAND" > "$RUN/area.json"

jq -e '.data.results[] | select(.objectId==12088 and .mesh_available)' "$RUN/search-post.json"
jq -e '.data.results[] | select(.objectId==16052 and .mesh_available)' "$RUN/search-bench.json"
jq -e '.data | select(.coverage=="complete" and .min_z_cm==1058.59375 and .max_z_cm==1058.59375)' "$RUN/area.json"
```

Параметры `--shape` и `--tolerance` в **метрах**, координаты `area` в **см**. В этом поиске с нативными мешами найдено по одной детали: стойка **12088** (`SM_NE_RinJiang_Pillar_02`, ≈0,5312 × 0,5312 × 3,1145 м) и скамья **16052** (`SM_Baltic_Bench_mdl`, ≈2,4648 × 1,1475 × 1,0645 м). Посмотрите `fit.rotation_xyzw`, `dimensions_source` и `bounds_cm`: эти кандидаты подходят без поворота; signed bounds привязаны к нативному pivot. `area` для прямоугольника сада показал полный охват, `min_z_cm = max_z_cm = 1058.59375`; это грунт острова, не отметка поверхности возможного настила. Для настила используйте `area --map MAP.pugc --meshes KIT.zip --surface placements` с `--ids` или диапазоном Z.

Режим с полными архивами подходит для поиска. Для сборки и рендера достаточно комплекта выбранных моделей. Чтобы повторить происхождение кадров и состав исходного комплекта, используйте сохранённый `work/study/kit.zip`, если он присутствует. Иначе извлеките минимальный комплект; хеш нового архива не обязан совпасть с хешем из стенда:

```sh
KIT="$PWD/work/study/kit.zip"
if [ ! -f "$KIT" ]; then
  KIT="$RUN/kit.zip"
  pugc --json fetch-assets --ids 12088 16052 --meshes "$MESHES" \
    --textures "$TEXTURES" --out "$KIT" --summary > "$RUN/assets.json"
fi
```

При exit 4 прочитайте `diagnostics`, `geometry_coverage` и `material_coverage`; не подменяйте нативный меш прокси и не считайте записанный частичный архив полным.

## 2. Привязать авторский план к базе

В стенде исходная пустая база сохранена в `work/dot/O/A/base.json`, исходник автора — `work/dot/log/A/O/1.txt`. Для повтора используйте её копию; без неё создайте новый пустой проект. Для существующей пользовательской карты вместо `init` нужно импортировать её неизменённую пару, проверить занятый участок и составить рецепт на полученную ревизию; не предполагать, что он пуст.

```sh
if [ -f work/dot/O/A/base.json ]; then
  cp work/dot/O/A/base.json "$RUN/base-O.json"
else
  pugc --json init "$RUN/base-O.json" --name "Сад с просветом"
fi
```

Точное размещение из принятого прогона A/O; Z всех оснований **1058.59375 см**, `sx=sy=1`, у скамей `sz=1`. Стойки образуют две дуги разной высоты по бокам свободного пути. Таблица содержит координаты и повороты, а не оценки по картинке.

| ID | objectId | X, см | Y, см | yaw, ° | sz |
| --- | ---: | ---: | ---: | ---: | ---: |
| south.entry | 12088 | 38900 | 50580 | 0 | 0.68 |
| south.bend | 12088 | 39550 | 50305 | 0 | 0.88 |
| south.crest | 12088 | 40120 | 50165 | 0 | 1.28 |
| south.end | 12088 | 40820 | 50345 | 0 | 0.88 |
| north.entry | 12088 | 39180 | 51540 | 0 | 0.88 |
| north.rise | 12088 | 39620 | 51820 | 0 | 1.08 |
| beacon | 12088 | 40120 | 51910 | 0 | 1.78 |
| north.fall | 12088 | 40620 | 51740 | 0 | 1.28 |
| north.end | 12088 | 41080 | 51480 | 0 | 0.68 |
| turn | 16052 | 40460 | 50515 | 32 | 1 |
| rest | 16052 | 39730 | 51465 | 180 | 1 |

Преобразование таблицы в нативный JSON ниже нужно только для воспроизведения документа. Это **не** авторский генератор прогона: автор A подал готовый JSON, а стенд добавил общий namespace `assembly: garden` и рецепт с ревизией/проверкой. Участок защищён проверкой `aisle`: прямоугольник Y=50890…51110 см, высота 220 см от грунта, вся длина участка. `clear_volume` проверяет внутренность объёма по статическим мешам; касание границы допускается.

```sh
cat > "$RUN/checks.json" <<'JSON'
{"schema":1,"checks":[{"id":"aisle","type":"clear_volume","min_cm":[38500,50890,1058.59375],"max_cm":[41500,51110,1278.59375]}]}
JSON
jq -n '[
  ["south.entry",12088,38900,50580,0,0.68],
  ["south.bend",12088,39550,50305,0,0.88],
  ["south.crest",12088,40120,50165,0,1.28],
  ["south.end",12088,40820,50345,0,0.88],
  ["north.entry",12088,39180,51540,0,0.88],
  ["north.rise",12088,39620,51820,0,1.08],
  ["beacon",12088,40120,51910,0,1.78],
  ["north.fall",12088,40620,51740,0,1.28],
  ["north.end",12088,41080,51480,0,0.68],
  ["turn",16052,40460,50515,32,1],
  ["rest",16052,39730,51465,180,1]
] | map({op:"add",id:.[0],fields:{
  objectId:.[1],at_cm:[.[2],.[3],1058.59375],yaw_deg:.[4],
  scale:[1,1,.[5]],assembly:"garden"
}})' > "$RUN/ops-O.json"

recipe() {
  base=$1
  ops=$2
  output=$3
  rev=$(pugc --json inspect "$base" | jq -er '.data.project_sha256')
  jq -n --arg rev "$rev" --slurpfile ops "$ops" \
    --slurpfile checks "$RUN/checks.json" \
    '{schema:1,base_sha256:$rev,operations:$ops[0],checks:$checks[0].checks}' > "$output"
}
recipe "$RUN/base-O.json" "$RUN/ops-O.json" "$RUN/recipe-O.json"
```

## 3. Предпросмотр кандидата, публикация, независимая проверка

Здесь `compose` без `--out` — **проверка кандидата в памяти**, не картинка. Публикация — та же команда с `--out` и SHA из успешного предпросмотра. Для A/O в стенде каждое из трёх действий вернуло exit 0. Для повторения всегда подставляйте свежий SHA своей сборки, а не ожидаемый исторический SHA.

```sh
build_checked() {
  stage=$1
  base="$RUN/base-$stage.json"
  req="$RUN/recipe-$stage.json"
  map="$RUN/$stage.pugc"
  test ! -e "$map" && test ! -e "$map.json" || return 1
  pugc --json compose "$base" "$req" --meshes "$KIT" > "$RUN/$stage-preview.json"
  candidate=$(jq -er '.data | select(.publication=="preview") | .pugc_sha256' "$RUN/$stage-preview.json")
  pugc --json compose "$base" "$req" --meshes "$KIT" --out "$map" \
    --expect-pugc-sha256 "$candidate" > "$RUN/$stage-publish.json"
  test -s "$map"
  test -s "$map.json"
  pugc --json verify "$map" "$RUN/checks.json" --meshes "$KIT" > "$RUN/$stage-verify.json"
  jq -e --arg h "$candidate" '.data | .publication=="published" and .pugc_sha256==$h' "$RUN/$stage-publish.json"
  jq -e --arg h "$candidate" '.data | .valid and .pugc_sha256==$h and
    any(.checks[]; .id=="aisle" and .status=="pass" and .coverage=="complete" and .obstacle_count==0)' \
    "$RUN/$stage-verify.json"
  jq -e --arg h "$candidate" '.pugc_sha256==$h' "$map.json"
  actual=$(sha256sum "$map" | cut -d ' ' -f 1)
  test "$actual" = "$candidate"
  sha256sum "$map" "$map.json" > "$RUN/$stage-pair.sha256"
}
build_checked O
```

Проверить также количество экземпляров и набор дополнений/правок относительно ожидаемого запроса. В стенде O содержит девять стоек, две скамьи и ни одной плиты; `aisle` вернул `pass`, полный охват, 0 препятствий. Стенд дополнительно проверял опору, ограничения композиции и сохранность игровых полей; это **не** обещание, что примерный запрос с одним `aisle` сам проверит все эти условия. При exit 2 прочитайте проваленные проверки; при exit 4 восстановите покрытие; при exit 5 проверьте `revision_conflict` или `candidate_changed` и обновите запрос/предпросмотр. Не обходите защиту удалением `--expect-pugc-sha256`.

## 4. Передать проверенную версию, затем сделать две правки

Передайте редактирующей сессии **O.pugc + O.pugc.json**, проверку `checks.json`, SHA обоих файлов и краткую карточку: единицы, какая версия выбрана, какие объекты разрешено менять, их текущие поля и что должно остаться нетронутым. Не требуется исходник автора. В опыте редактирующая сессия знала правила других заданий, но получила чужую карту лишь через короткую карточку из опубликованной/импортированной версии; это не «чистый» запуск модели без предшествующего опыта. Импорт служит восстановлению ID и полей в новой базе:

```sh
pugc --json import "$RUN/O.pugc" "$RUN/base-L.json" --receipt "$RUN/O.pugc.json"
pugc --json inspect "$RUN/base-L.json" --id turn > "$RUN/before-turn.json"
```

**Локальная правка L.** Карточка: `turn`, ресурс 16052, [40460,50515,1058.59375], текущий yaw 32°. Запрошено +17° только по yaw; нативный запрос передаёт **абсолютные 49°**:

```sh
cat > "$RUN/ops-L.json" <<'JSON'
[{"op":"update","id":"turn","fields":{"yaw_deg":49}}]
JSON
recipe "$RUN/base-L.json" "$RUN/ops-L.json" "$RUN/recipe-L.json"
build_checked L
sha256sum -c "$RUN/O-pair.sha256"
```

**Групповая правка W.** Импортировать **L**, не O, чтобы первое изменение не потерялось. В карточке перечислены обе скамьи: `turn` при X 40460, yaw 49° и `rest` при X 39730, yaw 180°. Изменить обе X на +70 см, не отправляя yaw в операции.

```sh
pugc --json import "$RUN/L.pugc" "$RUN/base-W.json" --receipt "$RUN/L.pugc.json"
pugc --json inspect "$RUN/base-W.json" --list > "$RUN/before-move.json"
cat > "$RUN/ops-W.json" <<'JSON'
[
  {"op":"update","id":"turn","fields":{"at_cm":[40530,50515,1058.59375]}},
  {"op":"update","id":"rest","fields":{"at_cm":[39800,51465,1058.59375]}}
]
JSON
recipe "$RUN/base-W.json" "$RUN/ops-W.json" "$RUN/recipe-W.json"
build_checked W
sha256sum -c "$RUN/O-pair.sha256" "$RUN/L-pair.sha256"
pugc --json import "$RUN/W.pugc" "$RUN/after-W.json" --receipt "$RUN/W.pugc.json"
pugc --json inspect "$RUN/after-W.json" --list > "$RUN/after-move.json"
```

Сверить состав и только разрешённые изменения по ID: после L изменился лишь угол `turn`; после W только X обеих скамеек, углы остались 49° и 180° (сравнивать численно с допуском на декодирование). Ни одна стойка и ни одна предыдущая пара не изменились. В записанном опыте это проверено, а `aisle` прошёл во всех трёх версиях. Источники факта: `work/dot/log/A/O/1.json`, `work/dot/log/B/L/1.json`, `work/dot/log/B/W/1.json`, а при отсутствии рабочей папки — сохранённые [попытки и нативные пары](../../experiments/dot/results/). Принятые хеши нативных бинарников:

| Версия | SHA-256 |
| --- | --- |
| O, исходный сад автора A | `31cadfc5a75f58f88a1c0b19a3eb89599c2a7411a15645e4ad8edaf6595502a8` |
| L, поворот от B | `e7265071c8d9d94b484ee8003fbed346c6540ea4b8adc619bd7eb6885e867ec8` |
| W, перенос от B | `36499d60610ab3ef138e24fb6f7df50ce24bc7a125b8d01818bcd0e28cc67b15` |

Исходная версия, промежуточная версия и новая версия не взаимозаменяемы. Хеши из протокола не следует ожидать от новой базы, созданной `init`.

## 5. Рендер и происхождение кадра

Нативные изображения записывались **с исходной версии O**, а не после правок L/W. Чтобы получить изображения результата правок, используйте W, повторите те же команды и сохраните отдельные доказательства. Для сравнения оставьте позы камеры, разрешение, свет и ресурсы равными. В опыте три ракурса имели 672×504 px, нативные материалы, профиль `presentation` и остров.

```sh
MAP="$RUN/O.pugc"                    # либо "$RUN/W.pugc", явно другая версия
mkdir -p "$RUN/views"
render_view() {
  view=$1
  shift
  prefix="$RUN/views/$(basename "${MAP%.pugc}")-$view"
  pugc --json preview "$MAP" --receipt "$MAP.json" --meshes "$KIT" \
    --offline --base-level "$ISLAND" --mode textured --style presentation \
    --size 672 504 "$@" --out "$prefix.png" --pick-index "$prefix.pick" \
    --report "$prefix.report.json" > "$prefix.cli.json"
  same=$(sha256sum "$MAP" | cut -d ' ' -f 1)
  jq -e --arg h "$same" '.data | .pugc_sha256==$h and
    .geometry_coverage=="complete" and .material_coverage=="complete" and
    (.render_fingerprint | length > 0)' "$prefix.cli.json"
  test -s "$prefix.png" && test -s "$prefix.pick" && test -s "$prefix.report.json"
  sha256sum "$prefix.png" "$prefix.pick" > "$prefix.files.sha256"
}
render_view plan --eye-cm 40000 50999 7050 --target-cm 40000 51000 1250 --ortho-height-cm 2900
render_view iso  --eye-cm 43000 47700 3650 --target-cm 40000 51000 1270 --ortho-height-cm 2900
render_view walk --eye-cm 41750 50740 1250 --target-cm 39600 51050 1270 --fov-deg 59
```

Если Chromium не обнаруживается автоматически, укажите `--chromium /путь/к/chromium` в команде. `--eye-cm`, `--target-cm` и ортовысота заданы в см, вертикальный FOV в градусах. Кадр не подтверждает невидимую геометрию и клиентскую физику; в O у камеры уровня глаз в индексе видны 10 из 11 объектов, хотя геометрическое покрытие полного набора не потеряно.

Контроль происхождения: из отчёта сохранить `pugc_sha256`, `render_fingerprint`, `camera_pose`, разрешение и доступные хеши мешей, материалов, острова, рендера и профиля. У каждой PNG и её индекса должна быть собственная идентичность. Для записанного O/plan прогона A: PNG SHA-256 `ba01b03c4ba6d6dbf2eee344b06a0e65fd1019872038f8b04871fa56836d1ee4`, fingerprint `9cc7c84eb055c9b9ddfc197695b5751aa621f372d74d30dbda56e285920ef38a`; запись в [сводке кадров](../../experiments/dot/results/frames.json). В его штатном PNG пиксель (362,181) попал в `rest`, ресурс 16052, индекс записи 10. Координаты относятся только к этому PNG, не к уменьшенному JPG-листу и не к W. Повторяемая проверка для оригинальных файлов стенда:

```sh
pugc --json pick work/dot/frames/A-plan.pick --frame work/dot/frames/A-plan.png \
  --pixel 362 181 > "$RUN/pick-original.json"
pugc --json import work/dot/O/A/O.pugc "$RUN/source-original.json"
pugc --json inspect "$RUN/source-original.json" --source-ref "$RUN/pick-original.json"
```

Используйте `source_ref.pugc_sha256` и `record_index` вместе, чтобы отследить объект из кадра; один номер записи не переносится между бинарниками. JPG-лист в слепой оценке объединяет три ракурса и служит только для просмотра. Передавайте пользователю нужную сохранённую пару, отчёт проверки и изображения с явной меткой **O** или **W**; если W не отрендерена, не подставляйте кадры O в качестве доказательства результата.
