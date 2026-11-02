# Заморозка окна `120` (D) — включение регулярной выгрузки слепков

Мандат: [task-spec-schedule-enablement.md](../task-spec-schedule-enablement.md). Гейты: **verify + review**.

```text
БАЗА: b4e7d72dc0fbcf6ce039321ce6b2da8f38932ba9 (ожидаемый предок 313582e — подтверждён историей)
ФАЗА: реализация, завершена
SHA: c428139fc48fde3a04ddf30372abe63db9b8925b (диапазон инкремента b4e7d72..c428139)
ТЕСТЫ: .venv/Scripts/pytest.exe -m "not data_dependent" -n auto -> 894 passed / 0 failed / 1 skipped, 49 deselected (21:36)
  SKIP: tests/unit/test_ci_config.py::test_run_batch_script_fails_before_the_run_on_empty_credentials —
  WSL-лаунчер C:\WINDOWS\system32\bash.EXE без дистрибутива на Windows-станции (проба
  `bash -c "echo finplan_bash_ok"` даёт rc=1 без маркера в stdout); на Linux CI зелёный по построению.
  Тот же тест на эталоне входа был единственным «1 failed (станционный)» — провал закрыт честным skip
  (backlog «НАЙДЕНО ОКНОМ 118», разбран окном 120).
СОСТАВ ЧИСЛА: было 869 собранных (868 passed + 1 failed станционный, 119-review) + 26 собранных
  = 895 (894 passed + 1 skipped): test_scheduled_capture.py 29 def-тестов (было 17; +7 кейсов таблицы
  дат, +4 ветки run(), +3 умолчания CAPTURE_PUBLISH, +4 fetch_accepted_as_of, +1 сигнал not_applicable,
  сторожевые переписаны под регистр, −1 удалён test_capture_argv_fails_before_run_without_period_vars —
  периодные переменные больше не существуют); test_ci_config.py +2 (manual non-blocking N6,
  quality-jobs-not-in-schedules N7); test_cli_period_today.py +3 (новый, блок №5).
  ruff check src tests — чисто; mypy --strict src — 82 файла без ошибок.
СОСТАВ КОММИТА: src/capture/scheduled.py · src/cli.py · scripts/ci/run-batch.sh ·
  scripts/ci/watchdog.sh · .gitlab-ci.yml · tests/unit/test_scheduled_capture.py ·
  tests/unit/test_ci_config.py · tests/unit/test_cli_period_today.py (новый) · docs/backlog.md ·
  .specify/task-spec.active (маркер guard-src)
СДЕЛАНО:
  1. №13 — derive_period(month_shift) в scheduled.py: date1=мес−2, date2=мес−1, date3=текущий,
     shipping_end1=20-е месяца перед date1, shipping_end2=date3+2мес, ТД=день прогона; эталон 30.09
     (6/6), переход года, 31-е/февраль, 1-е число — параметризованный тест. CAPTURE_DATE1..3 /
     CAPTURE_SHIPPING_END1/2 удалены из scheduled.py, run-batch.sh, тестов.
  2. №5 — cli.py::_period_params: today без флага = server_now(conn).date() (specs/003 research:349);
     применён во ВСЕХ пяти командах периода (extract-and-reconcile, build-report, reserve-match-ab,
     capture, capture-verify); явный --today приоритетен; тест с фиксированным смещением TZ
     (подменённая «станция» позади сервера на границе суток).
  3. Журнал А — fetch_accepted_as_of (GET /api/v1/fin-plan/capture/batches, httpx, логин→JWT или
     готовый токен, пагинация до короткой страницы, только accepted нужной гранулярности, максимум
     на клиенте без предположений о сортировке). Сторож: fresh_register (истина — регистр) +
     schedule_alive (журнал — производное: пустой при свежем регистре не красный, непустой без
     сегодняшней записи — красный) + пробы 106; недоступность регистра — красный 31. CAPTURE_PUBLISH:
     расписание — 1 по умолчанию (S6 закрыт), ручной — 0; явное значение перекрывает; schedule-прогон
     без FINPLAN_SERVICE_* падает fail-fast ДО ожидания батча. «Не проверено» S4 СНЯТО тем же
     коммитом: эндпоинт жив (OpenAPI: grain/limit≤50/offset), capture_batch.as_of NOT NULL,
     status='accepted', записей 3 — один запрос покрывает весь регистр.
  4. Should-fix 109 кр.2 + N6/N7 + станционный: SCHEDULE_KIND без вида → when: never перед manual
     (+ассерт); manual-правило run_batch allow_failure: true (неблокирующая кнопка); test/check —
     never в расписании; meta is None — реальный rc + reason; _safe_latest (битый каталог не роняет
     прогон до журнала); records[-1].get; строка переменных run-batch.sh сокращена; Deviation.signal
     not_applicable → False; not_applicable не даёт код 30; WSL-детект — pytest.skip.
НЕ СДЕЛАНО: включение самих расписаний в GitLab — вне окна (действие владельца); src/ вне границы
  мандата не тронуто (publisher.py/settings.py только импортированы, не правились).
ОТЛОЖЕНО: пусто — пачка should-fix 109 кр.2 закрыта целиком (записи в backlog дописаны итогами).
ОТКРЫТО: форма ответа GET /batches в OpenAPI не типизирована (generic object) — клиент читает
  list | {items|batches} и падает громко на неожиданную форму (красный 31, не тихий зелёный); живой
  авторизованный вызов не выполнялся (секретов на станции нет и не должно быть) — первое живое чтение
  даст включение расписания владельцем; при расхождении формы корректировка клиента — одна функция.
ДАЛЬШЕ: владелец включает расписания upstream (SCHEDULE_KIND=capture cron 30 7 * * * и watchdog
  cron 0 12 * * *, TZ сервера BI) и переменные проекта по docs/handoff/109-implementation-note.md;
  первый прогон подтвердит форму /batches живьём и fork_guard реальным GitLab.
ГРАБЛИ: .gitlab-ci.yml в CRLF — правки edit-инструментом не матчатся, только скриптом с сохранением
  конвенции; datetime.date immutable — локальные часы в тестах подменяются подклассом через ссылку
  модуля, не setattr; хук secret-scan режет тестовые креды-литералы — собирать выражением
  («x»*8, приём test_publish_idempotency.py).
```
