# Воспроизведение опытов AI V2

**Новая серия: [пять нативных авторов Dot, радикальные опыты, аудит и воспроизводимые архивы](dot/README.md).** Следующие исторические разделы о Qwen не являются основанием выбора AI V2.

[Протокол](../docs/research/BENCHMARKS.md) · [Условия переноса](TRANSFER.md) · [Дополнительная серия](EXTRA.md) · [Границы и поправки](EXTENSIONS.md) · [Аудит](../docs/research/AUDIT.md) · [Состояние работ](../docs/research/CHECKPOINT.md)

Сценарии выполняются **из корня репозитория** в отдельном клоне на Linux. Хранимые данные в `experiments/results/` и `experiments/media/` служат оригиналами для сравнения. Рабочие копии и новые результаты направляйте в `work/`. Если там уже есть незаконченный опыт, используйте другой клон для полного повтора. Скрипты подготовленных примеров исполняют Python и SQL, работают с внутренними API конкретной ревизии и не предназначены для ввода от неизвестных авторов. Выводы моделей из коротких заданий принимает отдельный ограниченный разборщик.

## Окружение

Нужны Python 3.12, Git LFS, curl, OpenSSL, Node.js 24 с npm, jq и Chromium для рендера. Для продолжения использованы CPython 3.12.14, Node.js 24.22.3, jq 1.7, OpenSSL 3.5.7, Chromium 156.0.8078.79 по пути `/usr/bin/chromium`, лимиты 8 ГиБ памяти и два ядра CPU, без GPU для моделей. При сопоставлении скорости учитывайте одновременный инференс и дисковый кэш. Время скачивания, установки и обучения модели не входит в тайминги ответов.

```bash
git clone --branch research/ai-native-v2 https://github.com/dokerrrrr/pugcthreejs.git
cd pugcthreejs
git lfs install --local
git lfs pull
mkdir -p work
python3.12 -m venv .venv
source .venv/bin/activate
export TIKTOKEN_CACHE_DIR="$PWD/work/tiktoken"
export XDG_CACHE_HOME="$PWD/work/cache" npm_config_cache="$PWD/work/npm"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2
export PUGCTHREEJS_ASSET_DIR="$PWD/assets"
python -m pip install . -r experiments/requirements.txt
python experiments/bootstrap.py tokens codec
pugc --json capabilities
jq -r '.lfs | to_entries[] | .value+"  "+.key' docs/research/baseline.json | sha256sum -c -
```

[Загрузчик](bootstrap.py) проверяет SHA-256 словарей токенизаторов и Git blob ID внешнего кодека. Веса нужны для генерации новых ответов и независимой сверки расхода по словарю соответствующей модели. Скачивайте их по мере необходимости. Базовые зависимости и точные версии измерительных библиотек в [requirements.txt](requirements.txt). Во всех командах ниже предполагаются это окружение и эти переменные.

## Пересчёт без генерации карт и новых ответов

```bash
python experiments/report.py
for file in totals.json adapter.json per-task.csv
do
  cmp "work/study/report/$file" "experiments/results/matched/$file"
done
python experiments/sensitivity.py
cmp work/study/sensitivity/summary.json experiments/results/sensitivity/summary.json
python experiments/vision_review.py plan > work/review-plan.json
python experiments/audit_evidence.py
python experiments/live/audit_reports.py --partial > work/physical.json
python experiments/live/test_audit_reports.py
python experiments/fragment_cost.py
cmp work/fragment-cost.json experiments/results/comparisons/fragment-cost.json
```

[Цена фрагментов](fragment_cost.py) измеряет текст существующих функций графа, решателей, правки по пикселю и файлов береговой сцены. Счётчик включает комментарии и завершающий перевод строки выбранного блока. Это стоимость передачи данного блока целиком, без оценки числа вызовов модели и эффективности соответствующей архитектуры.

[Сверка свидетельств](audit_evidence.py) охватывает подписи отложенной проверки, повторы и геометрию исходной матрицы, сводные данные двух кодеков, контрольные измерения дополнительных проб, поиск, планы сквера, SHA и привязки пикселей. В отдельном полном клоне доступны `--git` для контроля исходных коммитов, `--remote` для сверки с опубликованным HEAD и двумя прежними ветками, `--assets` для хешей трёх ресурсов. Не используйте `python -O`, проверки основаны на `assert`. Для текущей сверки снимка GitHub Issues можно добавить `--issues work/items.jsonl`. Одна строка объекта выдачи GitHub на задачу, поля как в [снимке](../docs/research/baseline.json), вместо `body_sha256` полный `body`. Включить также закрытые задачи. Этот файл с пользовательскими текстами остаётся локальным.

[Проверка ссылок](check_links.py) читает исходники прямо из Git. В полном клоне после публикации выполните `python experiments/check_links.py --issues work/items.jsonl` с тем же актуальным снимком. Относительные ссылки, пути к каталогам, история, ссылки на коммиты и простые заголовки Markdown проверяются по объектам коммита. Добавляются тексты только новых задач. Ссылки на прочие сайты подсчитываются отдельно без сетевого обхода. Проверка не обращается в GitHub и не подменяет сверку самого удалённого HEAD и чтение задач через API.

[Сверка отчётов](live/audit_reports.py) читает **только опубликованные** серии из `experiments/results/`. Флаг `--partial` разрешает текущие префиксы, `awaiting_report` означает полный журнал в ожидании сводки. Без флага нужна полная очередь со всеми отчётами. В полном клоне `--history` дополнительно сверяет все сохранённые версии JSONL. Скрипт восстанавливает текст запросов, включая новую сессию из сохранённых позиций, и проверяет разделение первой отправки и повтора. Сверяет исходные попытки, пересчитанные итоговые поля, SHA журналов и NUL-разделённых промптов, соответствие словарей и сводок. Старая локальная копия в `work/` на этот расчёт не влияет.

В каждой серии здесь физический расход. Выбор ресурсов сквера платится один раз на условие. В профиле первые ответы также включены один раз. Сумма не включает смоделированное чтение квитанции. У зрения счётчики движка и частей входа сохранены раздельно. Проверка чисел архива не запускает CLI и веса, не восстанавливает по хешу исходный ответ CLI и не заменяет проверки геометрии, команд `recheck` и `--tokenizer`. [Шесть регрессионных тестов](live/test_audit_reports.py) используют исходный журнал сквера и частные копии с подменами, в том числе сменой имени в памяти для переноса и перераспределением при прежней сумме.

[Первая матрица](results/matched) содержит подготовленные тексты, журналы попыток, токены обеих кодировок и сводки. У [пилота](results/pilot) другой состав. Не объединяйте их. `report.py` группирует строки и пересчитывает адаптер. `sensitivity.py` сверяет стоимость сообщений и считает альтернативные сценарии отправки истории. Визуальный план проверяет SHA 15 кадров, размер и камеры. Для художественной проверки участнику выдаётся только [анонимная форма](media/review/BLIND.md), исходники и объяснения организатора предварительно не показываются.

## Повтор на исходной базе

```bash
python experiments/fixtures.py --hold
python experiments/benchmark.py --repeat 3 --fronts BPDQH --out work/study/repeat
python experiments/report.py --src work/study/repeat --out work/study/repeat-report
```

Прочитайте [задания](briefs.json), [карточки](guides.txt), [программы](programs), [проверку результата](oracle.py) и [правило переноса](TRANSFER.md). Сопоставляйте исходные фрагменты, цену, результат декодирования, количество выходов и инварианты. Хеши в разных способах могут расходиться из-за порядка и числовой записи. Тайминги в исходном CSV сравнивают отдельно. Нельзя считать три выполнения одной программы тремя творческими ответами модели.

После полного повтора оставьте `work/study/runs` без изменений до перекрёстной проверки и испытаний отказов.

```bash
python experiments/cross.py
python experiments/negative.py
python experiments/graph_probe.py
python experiments/constraints_probe.py
python experiments/feedback.py
```

[Два кодека](results/probes/cross.json) сравнивают нативный JSON для 100 выходов матрицы и [отдельного проекта](media/tide/map.pugc). Эквивалентность данных после повторного кодирования не требует тех же байтов в другом кодеке. [Негативные пробы](results/probes/negative.json) демонстрируют важность проверки замысла. [Граф](results/probes/graph.json) и [решатели](results/probes/constraints.json) исполняют лишь части заданий, их расходы не сравниваются со всей матрицей. [Сокращение отчётов](results/probes/feedback.json) работает на сохранённых сообщениях.

## Проверка хрупких допущений

После `fixtures.py --hold` доступны отдельные запуски. Порядок ниже сохраняет полные данные в подкаталогах `work/study`. Три первых опыта используют также [исходные трассы](results/matched). Замер поиска по архиву способен занять несколько минут.

```bash
python experiments/direct.py
python experiments/spatial.py
python experiments/off_palette.py
python experiments/identity_audit.py
python experiments/edge_cases.py
python experiments/resource_probe.py
python experiments/recall.py
```

| Хранимый результат | Что проверять при повторе |
|---|---|
| [Прямые команды](results/direct) | Совпадение трансформаций для Bash и B, оплату чтения и подстановки SHA |
| [Индексы](results/spatial) | Хеши упорядоченных ID во всех запросах, время создания и выполнения отдельно |
| [Две кривые](results/oval) | Оба пересечения в исходной постановке, свидетельства по треугольникам, обе версии после явного изменения задания |
| [Адресация](results/probes/identity.json) | Геометрия с привязкой к ID и сохранённый порядок в 35 результатах |
| [Контрпримеры](results/probes/edge_cases.json) | Отказы и тихие ошибки при последовательной правке, неоднозначности, изменении зависимости и квитанции |
| [Нативный набор](results/resources) | Инвентарь, выдачу реальных команд, 2 792 проверки габаритов с допусками 1 и 6 см |

## Кадры, наблюдение и редактирование

```bash
python experiments/visual.py
python experiments/bootstrap.py clip
python experiments/image_probe.py
python experiments/showcase.py --negative
python experiments/sight.py
python experiments/blind_review.py build
python experiments/blind_review.py smoke
```

В `work/study/visual` формируются свежие кадры, маски и метрики CLIP. [Эталонные кадры](media/review) остаются базой последующих слепых показов. Установки браузера и рендера могут менять отдельные пиксели. Сверяйте позу, размер, хеш карты, полноту покрытия и собственную привязку PNG к индексу. [Павильон](media/tide) собирается отдельно в `work/study/showcase`. `sight.py` использует материалы исходной демонстрации и подготовленный для неё набор. Форма для оценки пишется в `work/blind.html`. Последняя команда имитирует ответы без участия человека и проверяет их сохранение, не добавляя тестовые данные в результаты.

## Языковые модели

[Подробный разбор](../docs/research/MODEL_TRIALS.md) · [Основные задания](live/spec.py) · [Парная серия](live/paired.py) · [Анализ по общим успехам](live/compare.py)

Обе короткие серии завершены. Проверка **без** загрузки весов или повторной генерации выполняет контрольные решения, сверяет коды ответов, ошибки и SHA выпущенных карт, затем пересчитывает разногласия по общим заданиям и семенам.

```bash
python experiments/live/report.py --recheck --out work/primary
python experiments/live/paired.py report --out work/paired/metrics
cmp work/primary/summary.json experiments/results/live/summary.json
cmp work/paired/metrics/summary.json experiments/results/paired/summary.json
python experiments/live/compare.py
for name in live paired
do
  cmp "work/comparisons/$name.json" "experiments/results/comparisons/$name.json"
done
```

Для независимой проверки **токенизации** необходимы два GGUF. Версии, имена файлов и SHA заданы в [спецификации](live/spec.py). Команда загружает только словарь при открытии локального файла. Предупреждение движка о нулевой длине обучающего контекста в режиме `vocab_only` не относится к генерации.

```bash
python -m pip install llama-cpp-python==0.3.38 --only-binary=llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
for name in qwen4 coder15
do
  python experiments/bootstrap.py "$name"
  python experiments/live/compare.py --tokenizer "$name"
  cmp "work/comparisons/$name.tokens.json" "experiments/results/comparisons/$name.tokens.json"
done
```

Только для независимой **новой** репликации, в чистой отдельной копии, используйте `python experiments/live/run.py ИМЯ` и `python experiments/live/paired.py ИМЯ`. Для чтения этих новых результатов задайте соответственно `--src work/live/log` и `--src work/paired` у двух команд отчёта. Начальные [семь эпизодов](results/live/qwen4.partial.jsonl) байт в байт входят в Qwen3. В основном и парном опыте единица сохранения — целый старт с попытками, в [дополнительном цикле](CYCLE.md) — одна попытка. CPU-инференс занимает часы. Не смешивайте независимые реплики и исходные журналы.

## Возобновление после остановки

После установки окружения и подготовки `python experiments/fixtures.py --hold` один раз в новом клоне проверьте состояние ветки и процессы. [Сверка журналов](resume.py) откажется соединять расходящиеся префиксы. Ветка хранит [вход и контроли](results/cycle), полученные командами `python experiments/live/cycle.py prepare` и `python experiments/live/cycle.py controls`. Для продолжения используйте этот вход. Для новой независимой реплики подготовьте вход и пройдите все 100 контролей заново в другом клоне.

```bash
git status --short --branch
git ls-remote origin refs/heads/research/ai-native-v2
ps -C python,python3,python3.12 -o pid,etime,args
python experiments/resume.py check
python experiments/live/progress.py --history
flock -n work/model.lock python experiments/resume.py restore
```

[Чтение состояния](live/progress.py) сопоставляет сохранённую и рабочую копии, проверяет фактическую развилку каждой цепочки, порядок, seed и подпись. `--history` требует полной истории текущей ветки, в поверхностном клоне уберите этот флаг. Поле `versions` считает коммиты с изменениями соответствующего журнала вдоль первых родителей. `done` содержит число завершённых цепочек или показов. В опыте с клетками цепочка здесь заканчивается после независимой правки. `next_key: null` означает конец серии. Перед возобновлением разберите ненулевое `pending_bytes`, проверьте отсутствие активного писателя и выполните `restore`. Это диагностика, она не захватывает блокировку и не заменяет проверку промптов и карт раннером. Регрессии на копиях в памяти и во временном каталоге — `python experiments/live/test_progress.py`.

`restore` копирует только более длинное совместимое продолжение в `work/`. В случае обрыва последней строки сохраните оригинал отдельно перед отделением незаконченного хвоста. До старта сверяйте также состояние прежнего окружения, локальная блокировка действует в пределах одной рабочей папки. Следующие команды нужны только для незавершённых серий с установленными весами.

```bash
flock -n work/model.lock python experiments/live/cycle.py run qwen4
flock -n work/model.lock python experiments/live/cycle.py run coder15
python experiments/live/cycle.py recheck --src work/cycle
```

При возобновлении раннер проверяет подпись входа, поля каждой строки и восстанавливает выполненные операции в отдельном временном каталоге. Перенос абсолютного пути при импорте учтён в [правиле сравнения](CYCLE.md). `python experiments/resume.py snapshot` переносит только новые **полные** строки из рабочей области в `experiments/results`, не меняет журналы в `work/` и не выполняет команд Git. Результаты независимой реплики оставляйте в `work/`.

[Отчёт о цикле](live/cycle_report.py) без весов читается командой `python experiments/live/cycle_report.py`, с рабочей копии добавьте `--src work/cycle`. Для отдельной полной модели можно задать `--model qwen4` или `--model coder15`. Отдельная команда с `--tokenizer` проверяет промпты и расчёт последнего чтения по GGUF. Счётчик `actual` учитывает каждый вызов ровно один раз. В каждой строке интерфейса общий выбор снова оплачивается целиком. Цена отдельной формы относится к четырём её цепочкам.

## Передача галереи

[Условия](GALLERY.md) · [выводы и карты](../docs/research/GALLERY.md) · [программы](programs/gallery.txt) · [журнал](results/gallery/events.jsonl) · [вход](results/gallery/input.json) · [сводка](results/gallery/summary.json) · [карты и ракурсы](media/gallery).

Отдельная проверка с явно оплаченной передачей именованного генератора и сохранением разрешённого исключения при вставке. Данные не входят в замороженную матрицу. Для чтения опубликованных результатов сначала выполните пересчёт, для геометрической проверки нужен также комплект `work/study/kit.zip` из `fixtures.py --hold`. Ключ `--codec` дополнительно подключает сверенный внешний кодек из `bootstrap.py codec`.

```bash
python experiments/gallery.py report --src experiments/results/gallery --root work/gallery-verify
cmp work/gallery-verify/summary.json experiments/results/gallery/summary.json
python experiments/gallery_check.py --codec
python experiments/gallery_visibility.py
cmp work/gallery-visibility.json experiments/results/gallery/visibility.json
```

Для независимого полного повтора в отдельной рабочей копии с подготовленными фикстурами выполните

```bash
python experiments/gallery.py prepare
flock -n work/gallery.lock python experiments/gallery.py run
python experiments/gallery.py report
python experiments/gallery.py frames
```

Первая команда пишет в `work/study/gallery/setup` и сохраняет также нефильтрованные ответы CLI. Подготовка одна. `run` последовательно выполняет 15 сеансов и пропускает полные строки лога. При технической остановке сначала сохраните и изучите папку незаконченной работы. `frames` берёт первый повтор B и сохраняет индекс к каждому изображению. Сверять следует совпадение замысла, деклараций проверки, именованных размещений и цен сообщений. Точное время, SHA архива с другими датами записи и кадры на разных устройствах могут различаться. Команда `recover` предназначена только для восстановления входа по **уже собранным** пяти полным ответам в папке setup, когда `input.json` ещё не записан. При этом длительность от первой до последней выдачи — нижняя граница.

## Выбор места из допустимых

[Постановка и статус](CHOICE.md) · [интерпретатор](live/choice.py) · [журнал контроля](results/choice/controls.jsonl) · [покрытие](results/choice/coverage.json) · [пары для независимой правки](results/choice/reference) · [подсчёт](live/choice_report.py).

Эта серия использует тот же неизменный [вход сквера](results/cycle/input.json), другие семена и задание на изменение всех трёх мест. Подготовленные входные карты взяты из двух положительных примеров P+. Оба отпечатка проверяются до каждого старта. В первой контрольной серии две пары скопированы из временного каталога до его освобождения. В опубликованном скрипте копирование входит в `controls`. Всего проверено четыре представления всех 1 800 планов отдельно для обоих направлений. Контрольные выпуски дали 16 ожидаемых успехов и 56 ожидаемых отказов. Расчёт числа пар проводится перебором позиций, без миллионов выпусков.

```bash
python experiments/live/choice.py coverage
python experiments/resume.py check choice-qwen4 choice-coder15
flock -n work/model.lock python experiments/resume.py restore choice-qwen4 choice-coder15
```

Только для неполного журнала после цикла сквера и проверки процессов. Для полностью новой реплики используйте отдельный каталог и `python experiments/live/choice.py controls --src work/new-conditions`, затем `--registered work/new-conditions` у команд стенда. Не добавляйте новую реплику в исходные результаты.

```bash
flock -n work/model.lock python experiments/live/choice.py run qwen4
flock -n work/model.lock python experiments/live/choice.py run coder15
python experiments/live/choice.py recheck --src work/choice
python experiments/live/choice_report.py --src work/choice
python experiments/live/choice_report.py --src work/choice --tokenizer
```

Для готового архива команды `recheck` и отчётов работают без `--src`. В обоих отчётах `own` содержит попытки дизайна и правки собственных вариантов, `supplied` — независимую правку заранее выданной версии. Отчёты без `--tokenizer` не требуют GGUF, запуск с ним заново проверяет токены промптов. Подпись серии включает параметры моделей, вход, опубликованные исходники и порядок заданий. Снимки `resume.py` различают эту серию и прежний сквер даже при одинаковых именах моделей.

## Независимые машинные показы

```bash
python experiments/vision_review.py fetch vision
flock -n work/model.lock python experiments/vision_review.py run vision
python experiments/vision_review.py report vision --src work/vision
python experiments/vision_review.py fetch smol
flock -n work/model.lock python experiments/vision_review.py run smol
python experiments/vision_review.py report smol --src work/smol
```

На каждом показе сохраняются три имени файлов для организатора, их SHA, текст запроса, ответ, число токенов, длительность и порядок. Модель получает изображения и описание без имён файлов. Заново одни и те же оценки не усредняются. Для проверки чувствительности см. [EXTRA](EXTRA.md). Структурированный формат позволяет проверить числа и длину ответа. Человеческое согласие и художественное качество он не гарантирует.

## Профиль навеса и парная диагностика

[Условия до инференса](PROFILE.md) · [Задания, расписание, допустимые профили](live/profile_spec.py) · [Проверка по файлам](live/profile_trial.py) · [Контрольные выпуски](results/profile/controls.json) · [Счётчик](live/profile_report.py)

Проба на готовой площадке проверяет способ выражения числового ритма и сравнивает две подсказки при первой ошибке. Исходные веса и контекст сквера сохранены. До первой генерации проведены 300 проверок представления, две формулы без таблицы, 24 отказа и четыре выпуска. Набор `controls.json` и его четыре пары уже находятся в ветке. Для отдельной репликации технических контролей указывайте новый каталог через `python experiments/live/profile_trial.py controls --src work/new-profile`. Не заменяйте оригиналы.

Сначала сверить прежние журналы, приготовить `work/study` и взять блокировку, как указано [выше](#возобновление-после-остановки). При возобновлении запускать по одной только неполные модели. У всех текстовых испытаний одна блокировка. Завершив серию клеток, можно проверить профиль теми же локальными весами перед освобождением места для зрительных моделей.

```bash
python experiments/live/test_profile.py
python experiments/live/progress.py --history
flock -n work/model.lock python experiments/resume.py restore profile-qwen4 profile-coder15
flock -n work/model.lock python experiments/live/profile_trial.py run qwen4
flock -n work/model.lock python experiments/live/profile_trial.py run coder15
python experiments/live/profile_trial.py recheck --src work/profile
python experiments/live/profile_report.py --src work/profile
python experiments/live/profile_report.py --src work/profile --tokenizer
```

У готового архива убрать `--src work/profile` при пересчёте. Обе команды отчёта поддерживают `--model ИМЯ`. Весам нужен проверенный SHA только для новой генерации и `--tokenizer`. Тесты читают контрольные пары и работают на искусственных данных во временном каталоге, без инференса.

Для успешных ответов в `maps/` хранятся обе части пары. Одинаковая геометрия в этом опыте имеет одно имя из направления и пяти перепадов. Файлы с одинаковым именем должны совпасть побайтно. `snapshot` и `restore` проверяют обе подписи и переносят пары до удлинения журналов. Прерванная между получением ответа и концом проверки генерация локально остаётся в `work/profile/staged`. Та же программа может закончить проверку по ней. Нельзя переносить непроверенные строки в общий журнал.

В `actual` учтены только фактические вызовы. В вариантах `R0` и `R1` к каждому отдельно отнесён весь первый ответ с исходным запросом. Для затрат всех вызовов действует тождество `actual = R0 + R1 − first`, если суммировать по всем формам. Повтор отправляет полную историю первой попытки. Ответ соседней ветви в неё не попадает. `nearby` — расчёт возможных предложений в ограниченном бюджете изменения, без нового выпуска или изменения результата работы модели.

## Разбиения сессий

[Интерпретация](../docs/research/SESSIONS.md) · [Счётчик](session_cost.py) · [Архив](results/comparisons/session-cost.json). Команды не запускают модели или сборку карт. Для каждой из двух кодировок проверяются все границы сессий при неизменном порядке задач. Суммы трёх опорных сценариев проверяются против исходной чувствительности.

```bash
python experiments/session_cost.py
cmp work/session-cost.json experiments/results/comparisons/session-cost.json
```

## Локальное чтение через MCP

[Результат и ограничения](../docs/research/MCP.md) · [SDK](mcp/evidence.cjs) · [Зависимости](mcp/package-lock.json) · [Обмен](results/mcp/wire.jsonl) · [Счётчик](mcp/cost.py). Сохранённый журнал пересчитывается в Python с двумя словарями, без установки SDK.

```bash
python experiments/mcp/cost.py --archive
cmp work/mcp/cost.json experiments/results/mcp/cost.json
```

Для независимого воспроизведения обмена в отдельном клоне используйте Node.js 24.22.3 с npm. Внутрипроцессный сервер умеет читать только два сохранённых отчёта. Он не выполняет команды карт и не вызывает внешние сервисы.

```bash
mkdir -p work/mcp
cp experiments/mcp/package*.json work/mcp/
npm --prefix work/mcp ci --ignore-scripts --no-audit --no-fund
node experiments/mcp/evidence.cjs
python experiments/mcp/cost.py
for item in wire.jsonl meta.json cost.json
do
  cmp "work/mcp/$item" "experiments/results/mcp/$item"
done
```
