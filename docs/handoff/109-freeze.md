БАЗА: d0dc27bd51033f48d38ca27b53c46a5954cb8773

# Заморозка окна 109 — Э1-А «выгрузка слепков по расписанию»

Мандат: [task-spec-scheduled-capture.md](../task-spec-scheduled-capture.md). Гейт: `review` (чисел не меняет).
Записка реализации: [109-implementation-note.md](109-implementation-note.md). Диф для гейта: `git diff d0dc27b..<SHA коммита кода> -- <файлы ниже>`.

## Файлы окна (только свои)

`src/capture/scheduled.py` · `scripts/ci/run-batch.sh` · `scripts/ci/watchdog.sh` · `.gitlab-ci.yml` ·
`requirements-dev.txt` · `tests/unit/test_scheduled_capture.py` · `tests/unit/test_ci_config.py` ·
`docs/handoff/109-*.md`. Не тронуты: `src/cli.py`, `fineness.py`, `operator_sheets.py`, `resolved_params.py`.

## Числа

- **Актуально после круга 1 ревью (`af2558f`): 869 passed, 0 skipped, 49 deselected.** Ниже — на `34dcc4a`.
- Набор кода `.venv/Scripts/pytest.exe -m "not data_dependent"` на дереве с изменениями окна: **864 passed, 0 skipped, 49 deselected** (29 мин 31 с).
  Из них новых окном: 27 (`test_scheduled_capture` 18, `test_ci_config` 9). Базовое число до окна не снималось на чистой базе
  (прогон был прерван и перезапущен) — приращение равно числу новых тестов по построению, не по замеру.
- `ruff check src tests` — чисто; `mypy --strict src` — 82 файла, ошибок нет.
- Мутации: отключён дедлайн ожидания → красный; `fork_guard` без сравнения namespace → красный.

## Открытое

Блокеры владельца и непроверенное — в записке реализации. Push в `origin` не прошёл (хост gitlab.karatov.co не резолвится).
