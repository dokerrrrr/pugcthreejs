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
