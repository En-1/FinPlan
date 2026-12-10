# Tasks: Подтверждение публикации по регистру (M1б)

**Input**: Design documents from `/specs/010-publish-register-confirmation/`

**Prerequisites**: plan.md, spec.md, research.md (D1–D12), data-model.md, contracts/publish-confirmation.md

**Tests**: включены — критерии приёмки (3)/(4) требуют тестового покрытия путей; мутационное
зондирование — задача реализации (принцип X).

**Organization**: по пользовательским историям; каждая история — независимо тестируемый прирост.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: можно параллелить (разные файлы, нет зависимостей)
- **[Story]**: принадлежность истории

## Phase 1: Setup (нет — проект существует)

Проект инициализирован, зависимостей новых нет (httpx/tenacity/pytest уже в манифестах). Фаза пуста.

## Phase 2: Foundational (Blocking Prerequisites)

- [x] T001 Перенести примитивы чтения `/batches` в `src/capture/publisher.py`: константа пути
      `BATCHES_PATH`, `_BATCHES_PAGE`, функция `_extract_batches` (дословно, с докстрингами);
      `src/capture/scheduled.py` — импорт вместо локальных определений, логика сторожа не меняется
      (research D7). Прогон `tests/unit/test_scheduled_capture.py` — зелёный без правок тестов.
- [x] T002 Расширить `PublisherSettings` и `load_publisher_settings` в `src/config/settings.py`:
      `post_timeout_seconds` / `poll_interval_seconds` / `poll_budget_seconds` + env
      `FINPLAN_SERVICE_POST_TIMEOUT_SECONDS` / `_POLL_INTERVAL_SECONDS` / `_POLL_BUDGET_SECONDS`,
      умолчания 90/5/600 (research D10, contracts/publish-confirmation.md §2); докстринги —
      конверт 90+600 ≥ 660.9 и роль `FINPLAN_SERVICE_TIMEOUT_SECONDS` (не меняется).
- [x] T003 Извлечь `_post_once` из тела tenacity-попытки в `src/capture/publisher.py`: POST +
      ветки 5xx/401-истёк дословно из текущего `attempt()`, параметр таймаута попытки №0
      (`post_timeout_seconds`) против клиентского полного у `attempt()` страховки (research D2).
      Существующие тесты `tests/unit/test_publish_idempotency.py` — зелёные без правок.

## Phase 3: User Story 1 — ворота подтверждения закрываются регистром (P1)

Цель: транспортный сбой POST → подтверждение по регистру без ожидания медленного ответа.
Независимая проверка: `test_publish_register_poll.py` — read-timeout POST, версия с нашим
отпечатком → успех из регистра, повтор POST не отправлялся.

- [x] T004 [US1] Реализовать опрос регистра в `src/capture/publisher.py`: `_await_confirmation`
      (бюджет-стена, период, счёт циклов) + `_find_version` (пагинация GET /batches,
      критерий D4: as_of+grain+accepted+отпечаток; чужой отпечаток → `PublishConflictError`
      с обоими отпечатками; 401 опроса → сброс токена на перелогин; транспортный сбой цикла →
      продолжение; парсинг as_of устойчив к 7 знакам, D8).
- [x] T005 [US1] Орестрация в `publish()` (`src/capture/publisher.py`): попытка №0 → TransportError
      → `_await_confirmation` → успех/конфликт/страховка `_post_with_retries` (без внутренних
      правок); `ValueError` формы — ERROR в журнал и страховка (D4). `PublishResult`:
      `confirmed_via`, `status_word` «создана (подтверждено регистром)», `created=True`,
      unknown_group_codes — устойчивый разбор D9 с вычитанием сентинела.
- [x] T006 [US1] Тесты `tests/unit/test_publish_register_poll.py`: подтверждение по регистру
      (TE + версия → успех, повтор не отправлялся); чужой отпечаток → конфликт; бюджет исчерпан →
      страховочный POST (200/409); все попытки упали → код 19 (`exit_code`); пагинация до
      находки; не-accepted не успех; сбой одиночного GET не прерывает опрос; сломанная форма →
      страховка; малые бюджеты (D12); шпион-клиент для kwarg `timeout` попытки №0; счётчик
      запросов против бесконечного цикла.

## Phase 4: User Story 2 — быстрый ответ: путь без изменений (P2)

Цель: живой ответ раньше короткого таймаута — прежний путь, опрос не включается.
Независимая проверка: 201 за секунды → ни одного GET /batches.

- [x] T007 [US2] Тест-ограждение в `tests/unit/test_publish_register_poll.py`: живой 201/200 →
      `confirmed_via="response"`, GET /batches отсутствует (счётчик в обработчике), отчёт CLI
      прежний; 409/422 до таймаута — прежние классы ошибок без опроса. Прогон существующих
      `tests/unit/test_publish_idempotency.py` без правок — регресс быстрого пути.

## Phase 5: User Story 3 — данные подтверждения идентичны (P3)

Цель: capture_id/отпечаток/числа/предупреждения — из регистра, по тем же правилам, что из ответа.
Независимая проверка: сверка полей результата обоих путей одной версии.

- [x] T008 [US3] Тесты идентичности в `tests/unit/test_publish_register_poll.py`: capture_id и
      числа из элемента регистра; unknown_group_codes — список/JSON-строка/None/мусор, сентинел
      вычитается (симметрия с HTTP-путём); `status_word`/`confirmed_via` различают каналы.

## Phase 6: Polish & Cross-Cutting

- [x] T009 Мутационное зондирование M1–M10 (research D11): точечные мутации в
      `src/capture/publisher.py`, прогон `tests/unit/test_publish_register_poll.py` (+ M10 — и
      HTTP-путь), фиксация красный/выживший; выжившая симметричная — доработка теста до красного.
      Запись результата — в заморозку.
- [x] T010 Канон юнит-набора: `.venv/Scripts/pytest.exe -m "not data_dependent"` (redirect в файл,
      чтение итога с явной кодировкой), сравнение с базой 1167/1/0; одно новое число — в заморозку;
      skip назван. ruff/mypy по канону репозитория.
- [x] T011 Сверка границ: сторож и `read_rows` не изменены поведенчески; `git diff --stat` не
      содержит файлов вне мандата; сверхмандатные находки — строкой в `docs/backlog.md`.

## Dependencies

```text
T001, T002 (параллельны) → T003 → T004 → T005 → T006 → T007 → T008 → T009 → T010 → T011
```

US1 — MVP: T001–T006 дают рабочий механизм; US2/US3 — ограждения поверх него.

## Числа канона (одно число на прогон)

- База юнит-набора: 1167 passed / 1 skipped / 0 failed.
- Новое итоговое число: **1194 passed / 1 skipped / 0 failed** (T010, прогон 2026-12-10, -n auto --durations=20, 59:06; 1167 + 27 новых test_publish_register_poll.py).
- Skip: существующий `tests/unit/test_ci_config.py:248` — bash-шим станции
  (C:\WINDOWS\system32\bash.EXE), тот же, что в базе 158-го окна; новых skip нет.
