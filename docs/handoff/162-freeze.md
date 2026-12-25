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

## Круг 2 — волна правок по решению владельца после PASS круга 1 (25.12)

> Круг 1 выше сохранён дословно. PASS круга 1 обнулён волной (правки меняют поведение на сбойных
> путях) — гейт review запускается кругом 2 по обновлённому дифу.

```text
БАЗА: 21f4520 (без изменений)
ФАЗА: реализация, круг 2 — волна правок, завершена (гейт review круг 2 — следующий шаг)
SHA: 346bb25 (волна: 80b9e6a..346bb25, 5 файлов, +203/−36; полный инкремент окна — 21f4520..346bb25;
     эта правка заморозки — следующим docs-коммитом, кода не несёт)
ТЕСТЫ: env -u PYTHONPATH .venv/bin/python -m pytest tests/unit tests/contract -q
       -> 1237 passed / 0 skipped / 0 failed (30,9 с; повторено оркестратором на 346bb25)
  SKIP: нет; полный набор — не запускался (как в круге 1), после пуша — CI-джоба test
  ЛИНТ И ТИПЫ: ruff check src tests — чисто; mypy --strict src — чисто (88 файлов)
СОСТАВ ЧИСЛА: 1229 круга 1 + 8 новых = 1237.
       +3 tests/unit/test_publish_register_poll.py: test_healthz_3xx_4xx_is_a_neutral_warning
         ×2 [404-not-routed, 302-redirect],
         test_healthz_probe_error_outside_transport_error_does_not_break_the_publish
       +5 tests/unit/test_train_grains.py: test_resolve_grain_timeout_table +2 параметра [nan, inf],
         test_engine_refuses_duplicate_task_names_in_sequential_mode_too,
         test_engine_kill_of_an_exited_but_unpolled_grain_in_finally_is_a_no_op,
         test_engine_kills_all_active_grains_on_keyboard_interrupt_in_sleep
       Усилены без изменения числа: test_transport_failure_of_the_poll_probes_healthz_once_per_cycle
       (пин уровня WARNING), test_healthz_up_means_the_insert_is_going (пин INFO),
       test_non_numeric_timeout_is_disabled_with_a_warning (nan/inf),
       test_train_refuses_grain_name_colliding_with_a_step_before_launch (шпион wait_for_batch_arrival,
       readiness не вызывался, бандла и журнала поезда нет)
СОСТАВ КОММИТА: src/capture/publisher.py, src/capture/scheduled.py, src/capture/train_grains.py,
       tests/unit/test_publish_register_poll.py, tests/unit/test_train_grains.py
СДЕЛАНО (все should_fix и nit гейта круга 1 — docs/backlog.md, раздел «DEFERRED … ОКНА 162»):
       A) healthz — три класса: транспорт/5xx → WARNING «Сервис недоступен»; 2xx → INFO «отвечает —
       идёт вставка»; 1xx/3xx/4xx → нейтральное WARNING «маршрут пробы не подтверждён, класс сбоя
       не определён» (3xx — сюда, а не «отвечает»: redirect не доказывает живость);
       B) проба ловит httpx.RequestError — ошибка пробы не роняет публикацию;
       C) коллизия имён проверяется на входе run() (_train_grain_names), до get_connection и
       wait_for_batch_arrival; duplicate_names принимает и строки (Sequence[GrainTask | str]) —
       поезд и движок проверяют одной функцией; проверка движка остаётся страховкой;
       D) nan/inf тайм-аута зерна → то же предупреждение и выключение (math.isfinite);
       E) запинирован уровень WARNING у «недоступен (healthz»;
       F) тесты трёх непокрытых веток: дубли при parallel=False, kill завершённого, но не
       опрошенного зерна, KeyboardInterrupt в sleep.
       Мутации: у автора по каждому пункту красные; WA–WE (нейтральная ветка 3xx/4xx убрана;
       RequestError → TransportError; проверка на входе никогда не истинна; без isfinite;
       warning → info) перепроверены независимым делегатом — все красные, файлы возвращены
       побайтово (sha256sum -c OK).
НЕ СДЕЛАНО: ничего из списка волны
ОТЛОЖЕНО (docs/backlog.md): вне раздела 162 ничего не добавилось; прежние — _echo_grain_log в
       память, nit 401, отступы meta_payload
ОТКРЫТО: текст предупреждения тайм-аута «не разбирается как число» теперь покрывает nan/inf,
       которые числом разбираются, — формулировка неточна (одна строка; backlog)
ДАЛЬШЕ: гейт review круг 2 на 21f4520..346bb25 (docs/gates/162-review.md, круг 2 сверху); при PASS —
       push origin main, поезд — владелец (первый поезд после пуша — живой контроль)
ГРАБЛИ: те же три, что в круге 1
```

