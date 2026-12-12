# Воспроизведение опытов AI V2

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

[Загрузчик](bootstrap.py) проверяет SHA-256 словарей токенизаторов и Git blob ID внешнего кодека. Веса нужны только для генерации новых ответов. Скачивайте их по мере необходимости. Базовые зависимости и точные версии измерительных библиотек в [requirements.txt](requirements.txt). Во всех командах ниже предполагаются это окружение и эти переменные.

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
```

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

Только для новой генерации нужен пакет `llama-cpp-python`. Веса не хранятся в репозитории. Запуски на CPU могут занимать часы.

```bash
python -m pip install llama-cpp-python==0.3.38 --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
python experiments/bootstrap.py coder15 qwen4
python experiments/live/run.py coder15
python experiments/live/run.py qwen4
python experiments/live/report.py --src work/live/log --recheck
python experiments/live/paired.py qwen4
python experiments/live/paired.py coder15
python experiments/live/paired.py report --src work/paired
```

[Спецификация](live/spec.py) и [парная серия](live/paired.py) фиксируют условия двух разных опытов. [Начальные семь эпизодов](results/live/qwen4.partial.jsonl) входят в более длинный журнал Qwen3 и второй раз не учитываются. После прерывания проверьте целостность отдельных строк JSONL и уникальность `task, interface, seed`. Не запускайте два процесса с одним выходным файлом. Старты с сохранённой тройкой пропускаются. Скопируйте наиболее полную совместимую версию журнала в рабочую директорию только если её там ещё нет. Для продолжения этой ветки следуйте [контрольной точке](../docs/research/CHECKPOINT.md).

[Дополнительный цикл](CYCLE.md) использует собственный протокол, другие семена и отдельный каталог.

```bash
python experiments/live/cycle.py prepare
python experiments/live/cycle.py controls
python experiments/live/cycle.py run qwen4
python experiments/live/cycle.py run coder15
python experiments/live/cycle.py recheck --src work/cycle
```

`prepare` выполняет поиск по полному архиву и измеряет участок. `controls` обязан закончить все 10 сочетаний. В этом опыте одна строка журнала — одна попытка, предшествующие успешные действия восстанавливаются заново в изолированной рабочей папке. Смена абсолютного пути источника при импорте учтена отдельно в [правиле сравнения](CYCLE.md). Для оценки нового запуска используйте его `input.json`.

## Независимые машинные показы

```bash
python experiments/vision_review.py fetch vision
python experiments/vision_review.py run vision
python experiments/vision_review.py report vision --src work/vision
python experiments/vision_review.py fetch smol
python experiments/vision_review.py run smol
python experiments/vision_review.py report smol --src work/smol
```

На каждом показе сохраняются три имени файлов для организатора, их SHA, текст запроса, ответ, число токенов, длительность и порядок. Модель получает изображения и описание без имён файлов. Заново одни и те же оценки не усредняются. Для проверки чувствительности см. [EXTRA](EXTRA.md). Структурированный формат позволяет проверить числа и длину ответа. Человеческое согласие и художественное качество он не гарантирует.
