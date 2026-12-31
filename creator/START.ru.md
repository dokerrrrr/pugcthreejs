# Создать карту, не разрабатывать Toolkit

На выходе нужны **два соседних файла**: `имя.pugc` и `имя.pugc.json`. Для следующего автора оставьте также базу, рецепт и отчёт о проверках. Используйте штатные статические объекты. Не меняйте настройки карты и не добавляйте игровые устройства, если пользователь этого прямо не просил.

**Необязательная поздняя QA-проверка щелей.** После завершения геометрии воспользуйтесь [scan-gaps](https://github.com/dokerrrrr/pugcthreejs/blob/feat/prop-atlas/docs/SCAN_GAPS.ru.md). Используйте существующие MAP.checks.json и утверждённую прежнюю версию: pugc --agent scan-gaps MAP.pugc --checks MAP.checks.json --primary-assembly ИМЯ_СБОРКИ --approved-baseline APPROVED.pugc. Отсутствие замысла не мешает обычному созданию карты и не даёт ложного PASS. Команда только проверяет, ничего не исправляет автоматически.

## Обязательно перед началом: скачайте полные файлы Git LFS

Для **полноценной работы инструменту нужны все три штатных файла целиком** (около 667 МиБ): нативные меши, текстуры и геометрия начального острова. Ни wheel, ни `Map-Creator.zip` их не содержат. Обычный GitHub «Download ZIP», частичный клон или клон с отключённым LFS могут содержать лишь маленькие текстовые указатели вместо настоящих файлов.

| Файл | Полный размер (байт) |
|---|---:|
| [`assets/ugc_meshes_all.zip`](https://github.com/dokerrrrr/pugcthreejs/blob/feat/prop-atlas/assets/ugc_meshes_all.zip) | 305 292 969 |
| [`assets/PUGC_Textures_Ready.zip`](https://github.com/dokerrrrr/pugcthreejs/blob/feat/prop-atlas/assets/PUGC_Textures_Ready.zip) | 382 952 125 |
| [`assets/mod_main_level.glb`](https://github.com/dokerrrrr/pugcthreejs/blob/feat/prop-atlas/assets/mod_main_level.glb) | 11 579 416 |

Если у вас checkout ветки `feat/prop-atlas`, установите Git LFS и из корня репозитория выполните:

```sh
git lfs install --local
git lfs pull --include="assets/ugc_meshes_all.zip,assets/PUGC_Textures_Ready.zip,assets/mod_main_level.glb" --exclude=""
git lfs ls-files
```

При sparse checkout убедитесь, что `assets/` и корневая `.gitattributes` доступны (в cone-mode: `git sparse-checkout add assets`). В списке `git lfs ls-files` у всех трёх файлов должна быть `*` (не `-`); сверьте фактические размеры с таблицей. Если файл начинается со строки `version https://git-lfs.github.com/spec/v1`, это указатель, а не содержимое.

Без checkout скачайте полные файлы по ссылкам в таблице через кнопку загрузки GitHub и положите их в один каталог, **не распаковывая ZIP-архивы**. В обоих случаях укажите этот каталог (для checkout это `assets/`) через `PUGCTHREEJS_ASSET_DIR`:

- Linux/macOS: `export PUGCTHREEJS_ASSET_DIR=/путь/к/пакетам`
- PowerShell: `$env:PUGCTHREEJS_ASSET_DIR='C:\Maps\packs'`

После установки CLI (см. ниже) выполните `pugc --json doctor --all --offline`. Не начинайте полноценную визуальную работу, пока все три пакета не скачаны и проверка их доступности не пройдена.

**Что вам дали?**

| Вход | Первое действие |
|---|---|
| Описание новой карты | `pugc --agent init work/base.json --name "Моя карта"`; дальше команды постановки и сборки в справочнике ниже. |
| Сохранённая карта | `pugc --agent import old.pugc work/base.json`, затем `pugc --agent inspect work/base.json --list --limit 12`. Сохраняйте изменённую пару под новым именем. |
| 3D: BSP, GLB, glTF или OBJ с материалами | Начните с `reference visual-start`: настоящие фотографии и рендеры исходника, не автоматический ремейк. |
| Фото без 3D | Используйте `pugc appearance board --help`: общий ракурс, видимые ориентиры, качественное сравнение, без выдуманной глубины. |
| Другой 3D-формат или сложная привязка | `pugc reference import --help`; геометрия и доступность сведений об отделке проверяются отдельно. |

Для новой или импортируемой карты создайте пустой каталог `work`. Для визуального альбома и каждой ревизии передайте **ещё не существующий** каталог, чтобы не затереть чужую работу. После неудачного запуска выберите новое имя или осмотрите оставленный неполный каталог.

**Если CLI ещё не установлен:** используйте wheel, выданный вместе со сборкой, или после публикации ветки скачайте [готовый wheel](https://raw.githubusercontent.com/dokerrrrr/pugcthreejs/refs/heads/feat/prop-atlas/docs/sectors/downloads/pubg_ugc_toolkit-1.3.0%2Bsector.17.3-py3-none-any.whl) и рядом в активном чистом Python ≥3.11 выполните `python -m pip install "./pubg_ugc_toolkit-1.3.0+sector.17.3-py3-none-any.whl[render,sector,source-materials]"`. Нужен OpenSSL; для парных кадров также `python -m playwright install chromium` или существующий Chromium. Никакой сборки из Git, npm или исходников для автора не нужно.

## Как подобрать штатную деталь

Для знакомого предмета проверьте исходную роль и число предметов. Если нужна новая конструкция, разложите её на видимые части и задайте им размеры в см. При подборе по форме сначала можно скрыть названия. Затем откройте карточку, проверьте исходное назначение, узнаваемые детали и вид со всех сторон.

```sh
pugc --agent atlas find "синяя металлическая бочка" --mode literal --single
pugc --agent atlas find "кольцо" --mode form --blind --size-cm 200 200 50 --min-opening-cm 55 55 --sheet rim.png
pugc --agent atlas show 16087 --scale 1.79 2.19 2.18 --sheet tire.png
```

На один обод подойдёт увеличенная покрышка. Выберите поворот и положение сами. Если нужна лишь поверхность, проверьте, куда уйдёт остальная геометрия. Сравните два варианта в одинаковых камерах. [Атлас и пример сборки вентилятора](https://github.com/dokerrrrr/pugcthreejs/blob/feat/prop-atlas/docs/PROP_ATLAS.ru.md).

## Используйте только нужную часть модели

Смело утапливайте объекты друг в друга на любую нужную глубину. Так можно спрятать кронштейны за фасадом, вставить опору в пол или оставить снаружи только обод покрышки. Не оставляйте щель и не сплющивайте модель ради раздельных габаритов.

```sh
pugc --agent atlas show 16087 --side +x --expose-cm 6 --backroom-cm 25
```

При выступе 6 см за плоскость уйдёт 21,893 см. В поле `embedding.past_back_cm` видно, сколько выйдет за отведённые 25 см. В обычной сборке для заглубления на 20 см укажите `"gap_cm":-20` в `place_relative` или `attach`. Для ручной работы по 3D задайте точку на плоскости, `"orientation":"parallel"`, `"anchor":"front"`, `native_front`, полный размер `size_cm` и выступ `"expose_cm":6`. При задании точки в игровых координатах добавьте `normal_game`.

Проверяйте то, что заметит игрок. Осмотрите стык, мерцание поверхностей и обратную сторону с доступных ракурсов. Геометрия сохраняется целиком, поэтому проверьте нужные проходы и высоту над головой через `clear_volume` или `walkable_route`. Видимый выступ или сужение пути допустимы по замыслу. Например, край балки служит укрытием. Укажите этот эффект в заметках или в `reason` ручного решения и проверьте, что нужный маршрут остался доступен. Скрытое пересечение само по себе исправлять не нужно.

## 3D-референс: автор ставит, инструмент измеряет

1. Откройте **изображения**, а не список граней. Снимите исходные виды на высоте глаз, подходы, переходы и детали. Добавьте подлинные скриншоты нужной версии файла. Для OBJ укажите известные единицы и ось вверх; не применяйте отражение автоматически. Без NAV задайте измеренную камеру глаз явно: добавьте `--player-camera EX EY EZ TX TY TZ` (точка глаз и цель в игровых см). Обзорные кадры без доказательства не объявляются игровыми. Для BSP разрешённые внешние материалы и модели можно подключить локально. Исходный рендер по умолчанию не подменяет недостающую отделку нативной: пропуски отмечаются. Нативные объекты из файла не появляются.

```sh
pugc --agent reference visual-start original.glb --reference-photo original.jpg --out original-book
pugc --agent reference visual-pick original-book --view 1 --at .52 .60
```

2. При желании добавьте `--stock-gallery`: каталог штатных превью появится на отдельной странице и не заменит исходную отделку. Откройте `original-book/START-HERE.html`: слева рендер оригинала, справа отдельные фото. Выберите **сами** штатный ID и одну точку на каждый объект. HTML-книга экспортирует `choices.json`. Для ручного JSON укажите реальный `geometry_sha256` из `book.json`. Пример формата (ID и координаты иллюстративные, не шаблон карты):

```json
{"schema":"pugc.manual-reference-choices/1","geometry_sha256":"<из book.json>","choices":[
  {"key":"entrance-left","mode":"place","stock":12005,"position_game_cm":[51000,51000,1600],
   "anchor":"base","rotate_deg":[0,0,90]}
]}
```

Вместо `position_game_cm` можно указать одну связку `"view":1,"at":[0.52,0.60]` с нужного изображения. Стандартный размер и оси означают размер каталога и нулевой поворот, а не размеры исходной детали. Чтобы поставить панель по выбранной плоскости, укажите `orientation:"parallel"`, конкретную лицевую сторону `native_front` (например, `"+y"`), `size_cm:[ширина,высота,глубина]` и при явных координатах `normal_game`. Большие цельные фасады, площадки и композиции разрешены: для каждой части укажите собственные ID и позу. Сверьте окна, проходы и типы видимых предметов с исходными видами.

```sh
pugc --agent reference visual-cost original-book choices.json --out cost-1
pugc --agent reference visual-edit original-book choices.json --out revision-1
pugc --agent reference visual-edit original-book changes.json --previous revision-1 --out revision-2
```

Чтобы изменить положение, повторите свой ключ с новым полным решением; удалить: `{"mode":"omit","key":"entrance-left"}`. Не строятся заборы из BSP-граней, фасады по маске, полы по NAV, лестницы по профилю или предметы из списка исходных моделей. `visual-brush` измеряет выделение. `visual-match` показывает реальные стороны штатных объектов, но не выдаёт готового решения для установки. Отказ от всех вариантов нормален. Для сравнения в текущей карте: `reference visual-audition original-book current.pugc my-a.json my-b.json --out trials`; принимаются только файлы явно заданных авторских вариантов, не папка с рекомендациями.

3. При обычном редактировании в game XYZ используйте пустую ручную базу (либо добавьте `--current old.pugc`, чтобы оставить уже существующие записи). Команды `place` и `compose` исполняют ваш выбор; правила базы сохраняются в спутнике при повторном импорте. Укажите отдельной записью каждый `add/update/delete`; `transform_set` допустим для явно перечисленных ID с количеством. Генераторы массивов, scatter, сборок, палитр или геометрических опор в референсной базе не работают.

```sh
pugc --agent reference visual-init original-book --out manual.json --name "Courtyard"
pugc --agent place manual.json door-left 12005 --at-cm 51000 51000 1600 --assembly Entry
pugc --agent build manual.json yard.pugc
pugc --agent reference visual-review original-book yard.pugc --out review-final
```

4. Сравните 2–3 полноразмерных **авторских** варианта одной сцены, затем итеративно проверяйте остальные районы и независимые маршруты. Слева в сравнении исходник, справа сохранённая пара; это не PUBG-клиент. `visual-preflight` проверяет подтверждения кадров, не выставляет художественную оценку.

[Подробно: камеры, пилоты и префлайт](https://github.com/dokerrrrr/pugcthreejs/blob/feat/prop-atlas/docs/sectors/VISUAL-WORKFLOW.ru.md) · [установка и границы .16](https://github.com/dokerrrrr/pugcthreejs/blob/feat/playable-reference-sectors/docs/sectors/USING-AS-MAIN.ru.md) · [обычные карты без 3D-референса](https://github.com/dokerrrrr/pugcthreejs/blob/feat/playable-reference-sectors/README.md).
