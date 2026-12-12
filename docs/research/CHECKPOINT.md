# Контрольная точка AI V2

12 декабря 2026, 04:59 UTC. Исследование остановлено по просьбе пользователя. Все запуски остановлены. [Промпт для нового чата](CONTINUE.md) содержит задачу и ограничения.

## Ветка и сохранность

- Репозиторий [dokerrrrr/pugcthreejs](https://github.com/dokerrrrr/pugcthreejs). Продолжать в [research/ai-native-v2](https://github.com/dokerrrrr/pugcthreejs/tree/research/ai-native-v2). Последний коммит перед этим сохранением `849a7215bcb70f20d533fa87e5db57eb9665e841`. Не сбрасывать ветку к нему.
- [Срез до исследования](baseline.json) содержит хеши веток, дерева и ресурсов, состояние и хеши текстов 19 старых issues. База `main` — `feb73a573a252ffefa1b386964ec3141d5f21356`. Ветка `archive/before-agent-workflow-cbffb2b` — `cbffb2beeadaea3757557f82d7c2f866696f474d`.
- При остановке повторная проверка вернула те же 19 issues, без изменений текстов, заголовков, состояния, счётчиков комментариев и времени обновления. 17 открыты, 2 закрыты. Новых задач и tracking issue ещё нет. Код исходного проекта не редактировался, в исследовательской ветке добавлены файлы под `docs/research/` и `experiments/`.

## Что уже выполнено

1. Изучены основная и архивная ветки, история, документация, код, ресурсы и старый план. Базовый Toolkit 1.1 с мешами, NPZ и внешним JS-кодеком прошёл 114 тестов. В обычном запуске тестов убрать переменную `PUGCTHREEJS_ASSET_DIR`, иначе тест неполного комплекта находит настоящие текстуры.
2. [Требования](REQUIREMENTS.md), [протокол](BENCHMARKS.md) и [задания](../../experiments/briefs.json) зафиксированы до замеров. [Источники](SOURCES.md) собраны, итоговый синтез ещё не написан. Внешние ссылки на Blender Manual и Wikibooks при автоматическом HTTP-запросе отвечали 403, перепроверить вручную или дать доступные дубли.
3. [Пять исполняемых интерфейсов](../../experiments/fronts.py), [гибрид](../../experiments/hybrid.py), [программы](../../experiments/programs), [правило переноса](../../experiments/TRANSFER.md). Исходный коммит для параметров H1/H2 — `cf7ed4e605bb6749d43d527227afbe822d6a35ac`. Параметры уже сохранены. [Граф](../../experiments/graph_probe.py) и [решатели](../../experiments/constraints_probe.py) проверены на отдельных задачах, без полной матрицы.
4. [Пилот](../../experiments/results/pilot) и [первый полный замер](../../experiments/results/matched). Три повтора × 17 задач × 5 интерфейсов. Успешны 255 подготовленных эпизодов с 20 выходными позициями на интерфейс за повтор. Совпала нормализованная геометрия, 100 потоков стабильны при повторе. Полные бинарники разных интерфейсов могут отличаться порядком и числовым представлением. Тайминги получены при параллельной нагрузке от локальной модели.
5. [Проверка двух кодеков](../../experiments/results/probes/cross.json) на 100 выходах и одной авторской сцене, всего 47 уникальных SHA. [Негативные пробы](../../experiments/results/probes/negative.json) и [сокращение отчётов](../../experiments/results/probes/feedback.json). Удаление крыши сохраняет пустой проход, но нарушает задание.
6. [15 сопоставимых видов](../../experiments/media/review), маски, карточки попаданий и CLIP. CLIP угадал 6 из 9 сочетаний ракурса и плана. Это не оценка красоты. [Павильон на берегу](../../experiments/media/tide) — отдельная свободная проба, 340 размещений 11 моделей, [бинарник](../../experiments/media/tide/map.pugc), [квитанция](../../experiments/media/tide/map.pugc.json), [кадр](../../experiments/media/tide/entrance.png), [генератор](../../experiments/programs/tide.py). Проверены проход и маршрут на мешах. [Правка по пикселю](../../experiments/media/tide/sight.json) без исходника меняет только запись 301 из 340. **Клиент PUBG не запускался.**
7. [Первая модель](../../experiments/results/live/coder15.jsonl) завершила 72 независимых старта, 139 ответов с учётом повторов, все повторно проверены. Контрольные решения 24/24. [Сводка](../../experiments/results/live/coder15.summary.json) показывает всего 5 успешных эпизодов. У [второй модели](../../experiments/results/live/qwen4.partial.jsonl) сохранено 7 из 72 стартов, 13 ответов. Незавершённая генерация отброшена. Условия [дополнительной серии](../../experiments/EXTRA.md) опубликованы, проверены 18 положительных и 18 отрицательных контролей. Сама дополнительная серия ещё не запускалась.

## Промежуточные результаты

[Суммы](../../experiments/results/matched/totals.json) и [постатейные данные](../../experiments/results/matched/per-task.csv), `tiktoken o200k_base`. В колонках сумма по 17 задачам за один проход. Холодный режим повторно оплачивает справку и нужные функции на каждой задаче. Серия оплачивает каждую один раз. Тёплый предполагает, что они уже есть. Адаптер — отдельный пересчёт сокращённых сообщений при тех же программах.

| Вариант | Холодный | Серия | Тёплый | Серия с адаптером |
|---|---:|---:|---:|---:|
| B, текущий CLI с написанной обвязкой | 16 314 | 6 223 | 5 067 | 4 093 |
| P, Python API | 9 317 | 5 333 | 5 084 | 3 203 |
| D, язык строк | 10 138 | 5 290 | 4 987 | 3 162 |
| Q, SQLite | 9 846 | 5 622 | 5 358 | 3 491 |
| H, Python, именованные детали, выборки и локальный поиск | 9 905 | 4 961 | 4 652 | 2 833 |

H дешевле B на 20,28% в серии и 8,19% при тёплом старте. На холодном старте меньше всего у P. Это однократный показ текста подготовленных программ, включая оплаченные вспомогательные функции и команды. Не включены скрытые рассуждения, изображения и повторная передача истории. Рейтинг не доказывает успешность у моделей или художественное превосходство. **Архитектура ещё не выбрана.**

## Как возобновить

Получить уже существующую ветку, прочитать `AGENTS.md`, `.agents/skills/pugc-map/SKILL.md` и документы выше. Локальные `work/` и `.venv/` не версионируются. При новом окружении использовать CPython 3.12, Node.js 24, npm, Git LFS и системный Chromium. Не запускать недоверенный код через экспериментальные исполнители. Для ответов моделей предусмотрены отдельные ограниченные интерпретаторы.

```bash
git clone --branch research/ai-native-v2 https://github.com/dokerrrrr/pugcthreejs.git
cd pugcthreejs
git lfs pull
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install . -r experiments/requirements.txt
python -m pip install llama-cpp-python==0.3.38 --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
export TIKTOKEN_CACHE_DIR="$PWD/work/tiktoken"
python experiments/bootstrap.py tokens codec qwen4
export PUGCTHREEJS_ASSET_DIR="$PWD/assets"
mkdir -p work/live/log
cp -n experiments/results/live/coder15.jsonl work/live/log/coder15.jsonl
cp -n experiments/results/live/qwen4.partial.jsonl work/live/log/qwen4.jsonl
python experiments/live/run.py qwen4
python experiments/live/report.py --src work/live/log --recheck
```

В существующем окружении не клонировать и не устанавливать лишнего. Проверить, что локальный журнал включает сохранённые строки. Раннер пропускает записанные тройки задача / интерфейс / seed. До запуска прочитать [спецификацию](../../experiments/live/spec.py). Модели и файлы загружаются с фиксированными ревизиями и хешами. Команда `bootstrap.py coder15 clip vision` нужна только для следующих серий. Веса занимают несколько гигабайт. Запуски лучше разделять по времени и следить за памятью. Ветка хранит сырые журналы, веса в неё не включать.

Для проверки существующих итогов достаточно `python experiments/report.py`. Для воспроизведения полной матрицы выполнить `python experiments/fixtures.py --hold`, затем `python experiments/benchmark.py --repeat 3 --fronts BPDQH --out work/study/repeat`. Сопоставить с сохранённой первой серией. Не заменять исторические данные. Для проб есть `cross.py`, `negative.py`, `graph_probe.py`, `constraints_probe.py`, `visual.py`, `image_probe.py`, `showcase.py --negative`, `sight.py`, `feedback.py` под `experiments/`. Для sight сначала собрать showcase. Для воспроизведения тестов исходной версии задать `UGC_TEST_SOURCE_NPZ=$PWD/tests/fixtures/blender/source.npz`, `UGC_TEST_MESHES=$PWD/assets/ugc_meshes_all.zip`, `UGC_TEST_JS_CODEC=$PWD/work/codec/pugc-codec-client.js` и убрать `PUGCTHREEJS_ASSET_DIR`.

## Осталось

- Закончить вторую модель и отдельно выполнить `python experiments/live/paired.py coder15`, `python experiments/live/paired.py qwen4`, `python experiments/live/paired.py report --src work/paired`. Проверить и сохранить полные журналы и сводки.
- Выполнить дополнительные проверки, описанные в [EXTRA](../../experiments/EXTRA.md). Бланк `media/review/BLIND.md` и код оценивания VLM пока не созданы. Для независимой машинной оценки подготовлены веса Qwen2.5-VL-3B-Instruct и проектор. Независимых человеческих оценок нет. Дополнить воспроизводимость и ограничения экспериментов.
- Написать синтез, сравнение концепций, результаты, решение, архитектуру и план. Затем создать на GitHub новые задачи и tracking issue. Подробнее в [промпте](CONTINUE.md). Отдельно проверить опубликованные ссылки и сохранность исходного снимка.
