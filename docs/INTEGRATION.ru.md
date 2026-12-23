# Как попробовать объединённую сборку

**Новая сборка поверх этой базы:** [версия .3, установка, карта сада и результаты проверок](ULTRA.ru.md). Ниже оставлена инструкция для неизменённой .2 из PR #72.

**Версия: `1.1.0+staticreview.2`.** Все 28 исходных PR собраны в одной тестовой ветке. Ничего сливать в `main` не нужно. [Скачать проверенный wheel](integration/downloads/pubg_ugc_toolkit-1.1.0%2Bstaticreview.2-py3-none-any.whl) · [Отзыв авторов и визуального проверяющего](integration/FEEDBACK.md).

![Аллея, смещение скамьи и отдельная правка кашпо](integration/promenade-overview.webp)

## Установка в новой папке

Команды для Bash, Python 3.11+ и установленного Git LFS. Пакет не содержит сам остров, геометрию и текстуры: три LFS-файла лежат в этом репозитории.

```sh
GIT_LFS_SKIP_SMUDGE=1 git clone --single-branch --branch integration/static-authoring-review https://github.com/dokerrrrr/pugcthreejs.git pugc-review
cd pugc-review
git lfs install --local
git lfs pull
export PUGCTHREEJS_ASSET_DIR="$PWD/assets"
python -m venv .venv
. .venv/bin/activate
(cd docs/integration/downloads && sha256sum -c SHA256SUMS)
python -m pip install "./docs/integration/downloads/pubg_ugc_toolkit-1.1.0+staticreview.2-py3-none-any.whl[render,scatter]"
pugc --version
python examples/island_review/replay.py --assets "$PUGCTHREEJS_ASSET_DIR" --out work/alley
```

В новой `work/alley` появятся исходная карта и две отдельные правки с парными JSON. Скрипт сравнит их с тем, что действительно сделали два автора. Исходная карта не меняется. Для трёх ракурсов каждой карты установите Chromium командой `python -m playwright install chromium`, выполните `pugc --json doctor --render --offline` и повторите скрипт с `--render` и **новой** папкой `--out`. Если браузер уже есть, можно указать `--chromium /путь/к/исполняемому-файлу`. Для работы без нового рендера уже приложен [полноразмерный PNG с индексом и точной командой выбора скамьи](../examples/island_review/README.md).

[Результаты и SHA файлов](integration/results.json): 12/12 проверок для каждой из трёх карт; независимый автор передвинул скамью на 1 м, второй автор нашёл нужное кашпо и передвинул на 60 см, не меняя остальные девять записей или правила игры. Третий проверяющий опознал движение скамьи на анонимном плане без подсказки. Ещё один сквозной тест воспроизвёл выбор и правку прибрежной галереи. 245 тестов прошли, 5 необязательных пропущены. Старые 55 пар карты/JSON воспроизвелись полностью.

Кадры сделаны настоящим Chromium в локальном Three.js. Загрузку, сохранение и коллизии в клиенте PUBG PC не проверяли. [Границы и подробная методика](INTEGRATION.md#actually-run-the-two-orders).
