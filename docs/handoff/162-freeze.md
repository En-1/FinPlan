# Заморозка и передача — окно `162` «Поезд: устойчивость к сбою сервиса fin-plan»

> Маршрут «правка без смены чисел» (записка → реализация → review), мандат —
> [162-opening.md](162-opening.md). Исполнение — оркестрация планирующего чата П14 в одной
> сессии по слову владельца: код — делегат `coder-deep`, независимая проверка мутаций —
> делегат `fast`, гейт review — следующий шаг той же сессии.

```text
БАЗА: 21f4520 (старт окна 162; предыдущий коммит — закрытие 161/М3)
ФАЗА: реализация, завершена (гейт review — следующий шаг)
SHA: e4da74e (реализация + записка 162-note.md; диапазон инкремента 21f4520..e4da74e;
     эта заморозка — следующим docs-коммитом, кода не несёт)
ТЕСТЫ: env -u PYTHONPATH .venv/bin/python -m pytest tests/unit tests/contract -q
       -> 1229 passed / 0 skipped / 0 failed (29,17 с; повторено оркестратором на e4da74e)
  SKIP: нет
  ПОЛНЫЙ НАБОР: не запускался — на маршруте без гейта verify не требуется (testing-baseline,
       «Двухуровневая схема на станции Hermes»); после пуша его гоняет CI-джоба test
  ЛИНТ И ТИПЫ: ruff check src tests — чисто; mypy --strict src — чисто (88 файлов)
СОСТАВ ЧИСЛА: 1214 базы (21f4520) + 15 новых = 1229; перепинованы 3 теста без изменения числа.
       +8 tests/unit/test_train_grains.py: test_engine_kills_and_waits_active_grains_when_on_complete_raises,
         test_engine_kills_active_grains_on_keyboard_interrupt,
         test_engine_kills_the_launched_grain_when_the_next_launch_fails,
         test_engine_refuses_duplicate_task_names_before_any_launch,
         test_duplicate_names_reports_each_repeated_name_once,
         test_train_refuses_grain_name_colliding_with_a_step_before_launch,
         test_non_numeric_timeout_is_disabled_with_a_warning,
         test_contract_pins_the_timeout_mark_and_the_kill_code
       +7 tests/unit/test_publish_register_poll.py: test_transport_failure_of_the_poll_probes_healthz_once_per_cycle,
         test_healthz_timeout_counts_as_unavailable ×2, test_healthz_5xx_counts_as_unavailable,
         test_healthz_up_means_the_insert_is_going,
         test_connect_error_skips_the_register_poll_and_goes_straight_to_insurance,
         test_confirmed_via_is_a_closed_literal
СОСТАВ КОММИТА: src/capture/train_grains.py, src/capture/scheduled.py, src/capture/publisher.py,
       tests/unit/test_train_grains.py, tests/unit/test_publish_register_poll.py,
       specs/011-parallel-train-grains/contracts/train-grain-orchestration.md,
       docs/handoff/162-note.md (+420/−48 кода и тестов)
СДЕЛАНО: 1) try/finally poll-цикла — kill всем активным, wait, re-raise; 2) duplicate_names:
       ValueError в движке до любого Popen; в поезде logger.error + return 1 до старта процессов;
       3) healthz-проба на транспортный сбой опроса регистра — один GET /healthz за цикл,
       «Сервис недоступен (healthz …)» / «Сервис отвечает — идёт вставка»; 4) поведенческий тест
       _UNDELIVERED_ERRORS (ConnectError → get_calls == 0, load_calls == 2); 5) confirmed_via:
       Literal["response", "register"]; 6) контракт train-grain-orchestration: «, таймаут» в эхе
       и сводке, код kill у таймаут-зерна, logger.warning при нечисловом тайм-ауте.
       Мутации: 11 красных у автора; M1/M2/M3/M4/M6 перепроверены независимым делегатом — все
       красные, файлы возвращены побайтово (sha256sum -c OK).
НЕ СДЕЛАНО: ничего из мандата
ОТЛОЖЕНО (осознанно, docs/backlog.md): _echo_grain_log читает журнал зерна в память (нужен
       стриминг); nit 401 на GET опроса (сознательное); отступы meta_payload publisher.py:287–298
       (косметика, вне мандата)
ОТКРЫТО: (а) коллизия имён на уровне поезда даёт exit 1 без записи в журнал поезда — новый
       статус журнала не вводился (иначе менялся бы контракт журнала/сторож); решение — за гейтом
       review; (б) маршрут /healthz взят из стандарта сервиса, с живым сервисом не сверен
       (запрещено дёргать): при ином маршруте журнал покажет «healthz HTTP 404», правка —
       одна константа
ДАЛЬШЕ: гейт review (docs/gates/162-review.md) на 21f4520..e4da74e; при PASS — свёртка строки
       роадмапа «162», push origin main, поезд — владелец; первый поезд после пуша — живой
       контроль, что успешная публикация не изменилась (все три зерна приняты)
ГРАБЛИ: (1) хук guard-src на станции Hermes не активен — маркер задачи не потребовался;
       (2) tmp/ прежних окон на станции отсутствует (tmp не в репозитории);
       (3) в tests/integration нет тестов publisher/scheduled/train_grains — точечный
       интеграционный прогон по предмету невозможен, предмет покрыт unit-фейками
```
