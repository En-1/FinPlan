# Мутационное зондирование: движок зерён поезда (окно 161, принцип X)

**Дата**: 2026-12-15 (вечер). **Метод**: якорные байтовые замены в `src/capture/train_grains.py` и
`src/capture/scheduled.py` → прогон целевых тестов (`pytest -x -q <targets>`) → байтовое
восстановление дерева (проверка по исходным байтам после каждого зонда). Драйвер —
`tmp/mutation_driver_161.py` (не коммитится, tmp/; прецедент 158).

**Критерий приёмки (T010)**: все зонды красные. Список мутаций — `tasks.md` T010 (M1–M7).

## Круг 1 (база 266684c): выжившая мутация M1 — дыра теста

Первый прогон (7 зондов) дал 6 красных и **одну выжившую** — M1 «параллель вырождается в
„запусти одно — дождись“» (`while pending:` → `while pending and not active:`). Причина — дыра
в `test_parallel_launches_all_before_any_completion`: коллбэк `on_complete` писал завершения в
ОТДЕЛЬНЫЙ список `completions`, а `events` содержал только запуски, поэтому проверка
`events[:3] == [launch×3]` была истинна **тавтологически** — порядок «старт до завершения» не
проверялся вовсе. Тест декларировал ловлю M1 в докстринге, но не имел для этого наблюдателя.

**Правка круга 2** (тест, не src): завершения пишутся в тот же поток `events`
(`events.append(("complete", ...))`), ассерт — «первые три события обязаны быть тремя запусками».
Число тестов не изменилось; канон не сдвинулся.

## Круг 2 (итог): 7/7 красных

| Зонд | Мутация (якорная замена) | Целевые тесты | Итог |
|---|---|---|---|
| M1 | движок: `while pending:` → `while pending and not active:` — параллель вырождается в цепочку «запусти одно — дождись» | `test_train_grains.py::test_parallel_launches_all_before_any_completion` | КРАСНЫЙ (после правки круга 2) |
| M2 | движок: на падении зерна `active.clear()` — работающие зерна выметаются, поезд не ждёт остальных | `test_train_grains.py::test_parallel_failure_does_not_stop_others` | КРАСНЫЙ |
| M3 | scheduled: `_train_exit_code` идёт `reversed(specs)` — итог — код последнего упавшего в порядке поезда | `test_train_grains.py::test_train_exit_is_the_first_failed_grain_in_train_order` | КРАСНЫЙ |
| M4 | движок: таймаут убивает, но `timed_out` не ставится — rc убитого (1) обрабатывается как обычное падение, 34 не возникает | `test_train_grains.py::test_timeout_kills_only_the_slow_grain`, `test_train_grains.py::test_train_timeout_journalizes_reason_and_exit_34` | КРАСНЫЙ |
| M5 | движок: `_echo_grain_log(result)` → `pass` — вывод зерна не попадает в журнал поезда блоком | `test_train_grains.py::test_echo_blocks_are_contiguous_and_carry_m4_lines` | КРАСНЫЙ |
| M6 | движок: финализация вторым проходом ПОСЛЕ всех poll'ов — `recorded_at` всех зерён один момент (не момент своего зерна) | `test_scheduled_capture.py::test_each_grain_record_is_written_at_its_own_step_moment` | КРАСНЫЙ |
| M7 | scheduled: таймаут-ветка возвращает вклад `None` — код 34 не участвует в «худшем из зерён» | `test_train_grains.py::test_train_timeout_journalizes_reason_and_exit_34` | КРАСНЫЙ |

Санити перед зондами: 7 целевых тестов зелёные на немуттированном коде. Дерево восстановлено
байтово после каждого зонда (assert драйвера); `git status` после прогона — только правка теста
круга 2.

Отчёт драйвера — `tmp/mutation_161_report.txt` (tmp/): «7 зондов — 7 красных; выживших: нет».
