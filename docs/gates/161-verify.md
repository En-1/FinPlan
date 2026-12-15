# Вердикт гейта — фича 011 «parallel-train-grains» (окно 161, М3 «Параллельность зерён поезда»)

## Круг 1 — АКТУАЛЬНЫЙ ВЕРДИКТ

verdict: **PASS**
commit: `3e1aa1c`
base: `da562b2`
предыдущий круг: нет — круг 1
gate: `/speckit-verify` → субагент verify (`20261215_12`, GLM-5.3), **один** прогон, без перезапусков
run: 2026-12-15 (вечер), область — инкремент `da562b2..3e1aa1c` (16 файлов, +2159/−113; диф гейту
`tmp/161-diff.patch`, сверен с `git diff --stat` — совпадает файл-в-файл)
вне предмета: нет — все 16 файлов инкремента трассируются в tasks.md: SDD-артефакты фазы specify
(spec/plan/research/tasks/data-model/quickstart/contract/чеклист — T-фазы), `src/`+`tests/` —
T001–T009, `mutation-probing.md` — T010, `docs/backlog.md` — строки OPEN-пунктов мандата,
`docs/handoff/161-freeze.md` — T013, `.specify/feature.json` — указатель фичи (guard-src)
suite: **1247 passed / 0 failed / 0 errors / 1 skipped** — команда
`.venv/Scripts/pytest.exe -m "not data_dependent" -n auto -q` (2157,37 с, pwsh станции);
ruff `check` 4 файлов инкремента — All checks passed; `mypy` 2 src-файла — Success: no issues.
Состав числа сверен collect-only: 1215 (база окна после 160) + 32 новых в
`tests/unit/test_train_grains.py` = 1247 — совпадает с заморозкой/`tasks.md` T011 дословно.

Наблюдательные скрипты standards-hooks (CLI-режим `--gate`): `process-set-budget.mjs --gate .` —
пустой вывод (норма); `posttool-check.mjs --gate . <16 файлов инкремента>` — пустой вывод (конфига
`.agents/posttool-check.json` нет — молчание скрипта норма); `task-spec-complete.mjs` не звался —
task-spec-файлов в инкременте нет (маршрут полный SDD). Замечаний нет.

### Ограничения утверждения

- **skip 1**: `tests/unit/test_ci_config.py:248` — bash-шим станции (прицельный прогон файла с
  `-rs`: «bash shim, команды не исполняет, rc=1»); тот же skip, что на базе окна; на CI не
  воспроизводится.
- Канон — набор `not data_dependent`; `data_dependent`-набор в гейт не входил (не предмет окна):
  его 3 падения вне инкремента 011 (не импортируют `scheduled`/`train_grains`) — строка в
  `docs/backlog.md` от этого инкремента.
- **Мутации**: гейт сам НЕ мутировал (read-only). Проверено: отчёт `mutation-probing.md`
  (7/7 красных, M1–M7 с якорями и целевыми тестами) есть и датирован; хвост драйверного отчёта
  `tmp/mutation_161_report.txt` — «7 зондов — 7 красных; выживших: нет»; правка круга 2 реальна в
  коде теста: `test_parallel_launches_all_before_any_completion` пишет запуски И завершения в
  ОДИН список `events` и ассертит `events[:3] == [launch×3]` — тавтология круга 1 устранена
  (раньше `events` содержал только launch).
- **A/B (критерий 2)**: гейт независимо пересчитал по артефактам `tmp/ab161/seq|par` (не веря
  отчёту на слово): полезная нагрузка `rows.csv.gz` (после распаковки) байт-в-байт равна по всем
  трём зернам (sha256 распакованного: summary cee0d77a502d, balances 4c67ed6f0ba6, sales
  beb6c5d63a28 — совпадают seq/par; строки 1152/384109/132248 с заголовком = 1151/384108/132247
  данных заморозки); `meta.json` равен по всем полям без `created_at`; файловое различие .gz —
  ровно байты позиций 4–5 (gzip MTIME), что и зафиксировано как OPEN-пункт. Версии каталогов
  совпадают именами (тот же отпечаток `<fp12>`) — `store.py` в инкременте не менялся (нет в дифе).
- **Критерий 1 (SC-001, ≤ 35 мин)**: живой контроль поездом ПОСЛЕ гейтов — условие мандата
  (решение план-контур/владелец), окном зафиксированы факты (A/B: seq 655 с → par 490 с, сумма
  путей → максимум, критический путь balances) — гейт проверил фиксацию, не живой прогон.
- Живой BI/сосед не звались: A/B артефакты — прогоны окна на read-only реплике; гейт их читал,
  новых прогонов не делал.

## must_fix

пусто

## should_fix

пусто

## nit

1. `specs/011-parallel-train-grains/contracts/train-grain-orchestration.md` (env-таблица) —
   контракт описывает `TRAIN_GRAIN_TIMEOUT_MINUTES` как «float > 0; ≤ 0 — выключен», но не
   фиксирует поведение нечислового значения; код (`scheduled.py:564-577`) при мусоре возвращает
   `None` — таймаут выключен (умысел обоснован в докстринге, покрыт
   `test_resolve_grain_timeout_table`). Документационная неточность внутреннего контракта.
2. там же, раздел «Формат журнала» — не описана таймаут-аннотация `, таймаут` в заголовке
   эхо-блока и строке сводки (`train_grains.py:109-110`, `scheduled.py:788`): код и тесты
   согласованы между собой, вариант «зерно убито по таймауту» в формате контракта не назван.
3. `train_grains.py:143-144` — словари движка ключуются именем зерна: теоретическая коллизия,
   если `CAPTURE_GRAIN=balances` (CLI `--grain` допускает `balances`, `src/cli.py:868`) при
   включённом `BALANCES_CAPTURE` — активная запись первого зерна затирается вторым, первый
   процесс теряет наблюдателя. Осознанной конфигурацией не является (primary = summary/detail,
  `CAPTURE_GRAIN=balances`+флаг balances — misuse; до М3 давал двойной захват того же зерна),
   REQ не покрывает; чинить в гейте нельзя — нигде, кроме записи здесь.

## deferred

- gzip-mtime (2 байта заголовка .gz) — `docs/backlog.md`, раздел «КАНДИДАТЫ», строка от 15.12
  (инкрементом); решение план-контур/владелец, следующим кругом по мандату.
- 3 падения data-набора (вне инкремента 011) — там же, строка от 15.12.
Оба пункта уже лежат в backlog самим инкрементом — работы гейта не требуют.

## Правки после `PASS`

пусто

## Трасса REQ → код → проверка

| REQ | Код (путь:строка) | Проверка (команда + результат) | Итог |
|---|---|---|---|
| FR-001 старты всех зерён предшествуют завершениям; состав — прежние флаги | `src/capture/train_grains.py:149-153` (параллельная политика: цикл `while pending` до любых poll-завершений); `src/capture/scheduled.py:921-940` (primary всегда + `_resolve_balances`/`_resolve_sales` — код флагов не правился) | канон 1247/1/0: `tests/unit/test_train_grains.py:134` `test_parallel_launches_all_before_any_completion` (запуски и завершения — в ОДНОМ потоке событий, `events[:3] == [launch×3]`); `test_scheduled_capture.py:565` (все три argv при флагах `=1`); флаг-выкл — тесты `run()` на дефолтном env без флагов (`test_scheduled_capture.py:396-408`) — одно зерно, зелёные | PASS |
| FR-002 один бандл readiness на поезд | `scheduled.py:907-909` (`save_bundle` ×1, до зерён), `912/930/937` (все три argv несут `--readiness <bundle>`) | канон: `test_train_computes_readiness_exactly_once` (:542), `test_train_passes_the_bundle_to_every_grain` (:557), `test_train_all_three_grains_carry_the_single_bundle` (`test_train_grains.py:512`) — зелёные | PASS |
| FR-003 каждое зерно — отдельный процесс, прежние argv | `train_grains.py:89-99` (`Popen` на зерно, stdout+stderr → файл зерна); билдеры argv не менялись (диф `da562b2..3e1aa1c`: `capture_argv`/`balances_capture_argv`/`sales_capture_argv` вне правок, `scheduled.py:580-626`) | канон: `test_capture_argv_carries_derived_period_and_publish` (:507), `test_capture_argv_flags_carry_readiness_bundle_symmetrically` (:531); идентичность прежним инлайн-блокам — `test_train_sequential_all_ok_indistinguishable_from_before` (`test_train_grains.py:468`) | PASS |
| FR-004 вывод зерна → по-зёрнный файл; в журнал поезда — цельным блоком | `train_grains.py:96-99` (файл `<log_dir>/<name>.log`, перезапись), `102-119` (`_echo_grain_log`: заголовок + содержимое дословно + закрывающая строка) | канон: `test_echo_blocks_are_contiguous_and_carry_m4_lines` (:241) — блок непрерывен, строки не чередуются; `test_train_summary_prints_final_summary` (:495) | PASS |
| FR-005 строки М4 (время фаз/групп) дословно | `train_grains.py:112-118` (`sys.stdout.write(text)` — байты файла зерна без перекодирования) | канон: `test_echo_blocks_are_contiguous_and_carry_m4_lines` — фикстура журнала зерна со строками «время=NN с» внутри блока; A/B живой: М4-строки в эхо-блоках `tmp/ab161-driver.out` (заморозка) | PASS |
| FR-006 финальная сводка: строка на зерно + итоговый код | `scheduled.py:773-795` (`_print_train_summary`), вызов `:973` | канон: `test_train_summary_prints_final_summary` (:495) — по строке на зерно (rc, длительность, статус записи) + итоговый код; незапущенные названы явно (:786) | PASS |
| FR-007 падение зерна не валит остальных; поезд ждёт всех (в т.ч. publish-19) | `train_grains.py:147-187` (цикл до исчерпания active; `failed` игнорируется в параллели: `if failed and not parallel`), `166-183` | канон: `test_parallel_failure_does_not_stop_others` (:156), `test_train_waits_for_the_publish19_grain_and_keeps_others` (:370 — критерий 3 мандата дословно) | PASS |
| FR-008 запись журнала в момент завершения СВОЕГО зерна, `recorded_at` — своего зерна, статусы прежние | `train_grains.py:166-183` (poll → `on_complete` немедленно, в порядке завершения); `scheduled.py:957-966` (коллбэк записи), `678/696/702/709/719/729` (`recorded_at=ctx.step_now()` — серверная шкала с якорем `arrival.server_time_at_end`, `:860-867`); статусы `ok`/`balances_ok`/`sales_ok`/`capture_failed`/`balances_failed`/`sales_failed` (+`moment_signal`) — `:691-751` | канон: `test_train_journal_follows_completion_order` (:437), `test_each_grain_record_is_written_at_its_own_step_moment` (`test_scheduled_capture.py:623`) | PASS |
| FR-009 итоговый код — «худшее из зерён» (первый упавший в порядке поезда; 30 — только без падений; 0 — все успешны); коды насквозь | `scheduled.py:754-770` (`_train_exit_code`: порядок `specs` = summary→balances→sales, первый ненулевой вклад; затем 30; затем 0) | канон: `test_train_exit_is_the_first_failed_grain_in_train_order` (:350 — 17+19+33→17, 19+33→19), `test_train_exit_balances_19_when_only_balances_fails` (:361), `test_train_exit_moment_signal_only_without_failures` (:385), `test_train_exit_failure_suppresses_moment_signal` (:396), `test_train_all_ok_exit_0` (:403), `test_train_no_version_codes_per_grain` (:413 — 1/32/33) | PASS |
| FR-010 таймаут зерна: kill, запись с причиной, код 34, env-настройка с дефолтом | `train_grains.py:141, 159-164` (kill превысившего); `scheduled.py:75` (`EXIT_GRAIN_TIMEOUT=34`), `81` (дефолт 90), `564-577` (`_resolve_grain_timeout_minutes`), `680-690` (ветка `grain_timeout` → вклад 34) | канон: `test_timeout_kills_only_the_slow_grain` (:217), `test_train_timeout_journalizes_reason_and_exit_34` (:480), `test_resolve_grain_timeout_table` (:63), `test_module_docstring_documents_the_timeout_code` (:67); мутации M4/M7 красные | PASS |
| FR-011 режим env: параллельный — дефолт, последовательный — откат с ранней семантикой | `scheduled.py:551-561` (`_resolve_parallel`: пусто → параллель, `0`/мусор → цепочка); `train_grains.py:154-157, 182-183` (`chain_stopped` — упавшее останавливает запуск последующих) | канон: `test_resolve_parallel_table` (:48), `test_train_sequential_mode_stops_chain_like_before_m3` (:454), `test_train_sequential_all_ok_indistinguishable_from_before` (:468), `test_sequential_stops_chain_on_failure` (:198) | PASS |
| FR-012 числа/отпечатки/строки зерён не меняются (A/B байт-в-байт) | `store.py`, зерна-CLI не в дифе (оркестрация только); A/B-драйвер — `tmp/ab161.py` (окно) | **независимый пересчёт гейта**: распаковка `rows.csv.gz` seq/par по трём зернам — контент байт-в-байт равен (sha распакованного совпадает), `meta.json` равен без `created_at`, .gz различие = ровно байты [4,5] (gzip MTIME — OPEN, backlog); `store.py` последний коммит до М3 (не в дифе) | PASS |
| FR-013 механика публикации не меняется; параллельные POST допустимы | `publisher.py` не в дифе; `publish` передаётся в argv как прежде (`scheduled.py:912/930/937`); контракт регистра §4.4–§4.7 не тронут | диф `da562b2..3e1aa1c`: publisher/store/cli не менялись (список 16 файлов); argv-билдеры — только докстринги; публикация в A/B выключена (`--publish` нет) — POST соседу не выполнялся | PASS |

## Критерии приёмки из спеки (мандат 1–5 = SC-001…SC-005)

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| SC-001/мандат 1: полная загрузка ≤ 35 мин (живой контроль поездом ПОСЛЕ гейтов) | PASS (по предмету окна) | факты/предпосылки зафиксированы заморозкой (seq 655 с → par 490 с — сумма → максимум, критический путь balances; readiness ~12 мин); живой контроль — план-контур/владелец первым поездом после гейтов, условие мандата, не предмет гейта |
| SC-002/мандат 2: A/B байт-в-байт, один as_of | PASS | независимый пересчёт гейта по артефактам `tmp/ab161` (контент трёх зерён байт-в-байт, `meta.json` без `created_at` равен, один as_of 2026-12-15T03:25:55); файловой уровень — 2 байта gzip MTIME, OPEN-пункт в backlog (правки в инкременте нет, `store.py` вне дифа) — не FAIL: контролируемая полезная нагрузка идентична, различие ортогонально режиму и старше М3 |
| SC-003/мандат 5: канон юнит-набора, одно число, skip назван | PASS | живой прогон гейтом: 1247/1/0 (`-m "not data_dependent" -n auto -q`), состав 1215+32 сверен collect-only; одно число в `tasks.md` T011 и заморозке; skip `test_ci_config.py:248` подтверждён `-rs` |
| SC-004/мандат 3: падение зерна — остальные завершаются, по-зёрнные записи, итог худший (в т.ч. publish-19) | PASS | зелёные тесты трассы FR-007/FR-009/FR-010 (в т.ч. `test_train_waits_for_the_publish19_grain_and_keeps_others`); мутации M2/M3/M4/M7 красные (отчёт) |
| SC-005/мандат 4: по-зёрнные блоки без переплетения, М4 дословно, сводка | PASS | зелёные тесты FR-004/FR-005/FR-006/FR-008; мутации M1/M5/M6 красные (отчёт + проверенная правка теста круга 2) |

## Архив

нет — круг 1.
