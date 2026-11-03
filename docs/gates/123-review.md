# Вердикт гейта — окно `123` «CI: работоспособный образ (bash + python)»

## Круг `1` — актуальный вердикт

verdict: **PASS**
commit: `2b306fe68818904a9404904826f3895a7ef99a75`
base: `ac88f0a45c00d4553fc2f19a4e768429c2d67a49`
предыдущий круг: нет (первый)
gate: `review` → субагент `reviewer` (GLM-5.3 / medium), **один** прогон, без перезапусков
run: 2026-11-03, область — инкремент `ac88f0a..2b306fe` (предмет — один коммит `2b306fe`;
   freeze-коммит `33f2b6f` за правой границей диапазона и не ревьюился)
вне предмета: нет
suite: 17 passed / 0 failed / 0 errors / 1 skipped — команда
   `.venv/Scripts/pytest.exe tests/unit/test_ci_config.py -v`; линт —
   `ruff check tests/unit/test_ci_config.py` → All checks passed. Полный набор на этом SHA —
   по заморозке `docs/handoff/123-freeze.md`: **911 passed / 0 failed / 1 skipped, 49 deselected**
   (состав числа 906 базы + 5 новых, новые — параметризация
   `test_script_jobs_have_bash_python_image[check|test|run_batch|watchdog|observe]`).

### Ограничения утверждения

- Полный набор (911/0/1 + 49 deselected, 1681.57s) самим ревью не перегонялся — числа взяты из
  заморозки на том же SHA; гейт гонял точечно изменённый файл (17/0/1 — совпало с заморозкой)
  и ruff на нём. Deselected не перепроверялись (`--collect-only` из заморозки: 912/961).
- `skip` `test_ci_config.py::test_run_batch_script_fails_before_the_run_on_empty_credentials` —
  станционный WSL-лаунчер bash без дистрибутива, тот же, что на входе окна; появление нового
  skip в этом файле — смотреть работоспособность bash станции (оговорено в заморозке).
- Статический регресс-тест доказывает конфигурацию CI, а не работоспособность образа на раннере:
  docker run не выполнялся (демон станции не поднят — оговорено в заморозке, «НЕ СДЕЛАНО»).
  Живое подтверждение — повторная проверка владельцем по runbook §6, вне рамок окна.
- Мутационное зондирование — задача реализации; ревью его не считает. Для оценки устойчивости
  регресс-теста прогнана симуляция helpers теста на мутациях образа (без правки файлов,
  перечислено в критериях ниже).

## must_fix

пусто. Диф чист: багов не найдено, секретов нет, границы файлов мандата соблюдены
(`.gitlab-ci.yml` · `tests/unit/test_ci_config.py` · `docs/deployment-schedule-runbook.md`),
семантика CI не тронута — инкремент состоит только из добавлений (82 вставки, 0 удалений
кроме контекста).

## should_fix (→ backlog, окно не грузит: вердикт — PASS)

1. `tests/unit/test_ci_config.py:105` (docstring теста) и `:88-89` (docstring `_image_ref`) —
   «digest допускаются» верен только для digest **после тега**: `python:3.13-slim@sha256:…`
   проходит, а `python@sha256:…` (digest без тега) тест валит с вводящим в заблуждение
   сообщением «базовый образ не python» — после rpartition `repo` пуст (`"python".rpartition(":")`
   → `repo=""`), `name="" ≠ "python"`. Направление ошибки безопасное (ложное срабатывание,
   не пропуск), registry в проекте нет («Без Container Registry», шапка CI) — не блокирует.
   Фикс: уточнить формулировку («digest после тега») либо брать name из части до `@` при
   пустом repo.

## nit (→ backlog вместе с should_fix)

1. `tests/unit/test_ci_config.py:85` — `SCRIPT_JOBS` ведётся вручную: будущий job с
   `bash scripts/…` в script под проверку образа не попадёт автоматически. Дёшево закрыть
   самопроверкой полноты — сравнение `SCRIPT_JOBS` с множеством job'ов, чей script зовёт bash
   (script бывает строкой — нормализовать).
2. `.gitlab-ci.yml` (default `before_script`) — `greenfield` (и `observe` до появления
   `observe.sh`) наследуют `pip install -r requirements-dev.txt` ради echo-скрипта. Не ломает
   (образ содержит python и pip), только время job'а; `before_script: []` в greenfield — если
   станет заметно.
3. `.gitlab-ci.yml` (default `cache`) — run_batch/watchdog pip-кэш не наследуют (job-level
   cache перебивает default целиком). **Сознательное решение**, подтверждено комментарием в CI
   и ГРАБЛЯМИ 2 заморозки; журнал `finplan-sync-journal` не задет. Если GitLab сервера ≥15 —
   multiple caches вернул бы pip-кэш этим job'ам: сверить версию сервера при удобном случае.

## Правки после `PASS`

пусто

## Критерии приёмки из task-spec

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| В CI задан `image:` python:3.x-slim, скрипты job'ов исполняются | PASS (статически; живой прогон — за владельцем по runbook §6) | мутационная симуляция helpers: `python:3.13-slim` → PASS; удаление `image:` / `docker:27` / `docker:27-alpine` / `python:3.13-alpine` / `python:3.13` → FAIL по нужному assert; registry-префикс, digest после тега, dict-форма → PASS |
| `test_ci_config.py` ловит отсутствие/регресс `image:` статически | PASS | та же симуляция: отсутствие → FAIL «нет image»; возврат к docker:*/alpine → FAIL «не python»/«alpine»; проверка по `yaml.safe_load`, не по регексам файла |
| Набор кода: 906/0/1 + 49 deselected (или рост назван), skip оговорён | PASS | из заморозки: 911/0/1 + 49 (рост назван: +5 = параметризация ×5); skip станционный WSL назван; точечный прогон файла гейтом: 17/0/1 — совпал |
| Заморозка + гейт PASS на одном SHA | PASS | freeze-коммит `33f2b6f` ссылается на SHA инкремента `2b306fe`; этот вердикт — на `2b306fe` |

Четвёртый пункт «Как понять, что готова» — повторная проверка включения — вне рамок окна по
заморозке («НЕ СДЕЛАНО»), делает владелец по runbook §6; гейту не подотчётен.

## Что проверено и выглядит корректно

1. **Семантика CI не сломана** — сверка diff: N7 (первое правило `schedule → never` в check и
   test), N6 (`manual` + `allow_failure: true` у run_batch на main), `.fork_guard` без правок,
   SCHEDULE_KIND-правила run_batch/watchdog/observe, `resource_group: finplan_capture`,
   `timeout: 4h`, кэш журнала (`finplan-sync-journal`, `when: always` у run_batch, `pull` у
   watchdog) — всё как было. Существующие тесты этих семантик зелёные в прогоне гейта
   (fork-контур, N6/N7, watchdog-кэш, расписание без SCHEDULE_KIND).
2. **Покрытие `default.image`** — `python:3.13-slim` (debian: bash по построению; минор = станции
   3.13.3) наследуют все job'ы; у 5 script-job'ов эффективный образ подтверждён тестом.
   `greenfield` — echo-only, bash не нужен, унаследованный образ/`before_script` не ломают.
   `before_script` (pip install) исполняем во всех job'ах — образ содержит python и pip;
   PIP_CACHE_DIR внутри `$CI_PROJECT_DIR` (требование раннера к кэшу) соблюдён.
3. **Runbook §6** — соответствует мандату и заморозке: ручной ▶ `finplan-capture` днём,
   критерий «job живёт дольше секунды» (до fail-fast переменных или ожидания батча, не
   `bash: not found`/ModuleNotFoundError), послойная фиксация дальнейших сбоев (переменные,
   креды, сеть, драйвер ODBC, батч BI). Место вставки между §5 и «Ограничениями», нумерация
   целостна.
4. **Кодировка/секреты** — кириллица в инкременте корректна (UTF-8, тесты и ruff проходят);
   секретов нет, `PIP_CACHE_DIR` — не секрет; правки входных артефактов (`Выборка.*`,
   `.mcp.json`) отсутствуют.

## Архив

(пусто — первый круг)
