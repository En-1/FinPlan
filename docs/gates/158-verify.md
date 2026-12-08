# Вердикт гейта — фича `009` «Единый readiness на поезд (М2)», окно 158

## Круг 1 — АКТУАЛЬНЫЙ ВЕРДИКТ

verdict: **PASS**
commit: `6c44e44`
base: `cdb7b3a`
предыдущий круг: нет (круг 1)
gate: `/speckit-verify` → субагент verifier (модель унаследована от окна 158), один прогон, без перезапусков
run: 2026-12-09, область — инкремент `cdb7b3a..6c44e44` (46f5b74 SDD → 7ba8cf1 T001–T012 → 2596f80 T013 → b7445a1 T014 → 12e7a83 T015 → 6c44e44 T016-заморозка); все коммиты диапазона — по предмету фичи 009, посторонних нет
вне предмета: строка не нужна
suite: 1167 passed / 0 failed / 0 errors / 1 skipped — команда
`.venv\Scripts\pytest.exe -m "not data_dependent" -n auto --ignore=tmp -q --no-header`
(3467.56 c на станции гейта; состав числа тот же, что в заморозке: 1129 базы + 38 новых);
линт и типы — `python -m py_compile` по 5 изменённым `src/`-файлам — 5/5 чисто, RC=0; отдельный
typecheck в каноне окна не заявлен

### Трасса REQ → код → проверка

| REQ | Код (`путь:строка`) | Проверка (команда + результат) | Итог |
|---|---|---|---|
| FR-001 вердикт один раз, до зерён, тем же набором проверок, `period_end`=date3 основного зерна | `src/capture/scheduled.py:677-686` (единственный в `run()` вызов `check_readiness(..., period_end=period.date3)`, до `save_bundle` и всех сабпроцессов); `:681-682` те же загрузчики настроек; `src/capture/service.py:243` `check_readiness` не изменён диффом | `pytest tests/unit/test_scheduled_capture.py -q` → 52 passed, в т..ч. `test_train_computes_readiness_exactly_once` (`calls==1`, `period_end==date3`); мутация C1 (дубль вызова) — КРАСНЫЙ; A/B-логи: «Свежесть снята» 3 (A) → 1 (B) | PASS |
| FR-002 бандл каждому сабпроцессу; зерно 2/3 без повторных проб | `scheduled.py:719-722` `save_bundle`; `:724`, `:779`, `:802` `readiness_path` в argv трёх зерён; `src/capture/readiness_bundle.py:153-165`; `service.py:219-241` `resolve_readiness` | `test_train_passes_the_bundle_to_every_grain`, `test_capture_argv_flags_carry_readiness_bundle_symmetrically`, `test_bundle_replaces_the_probes_and_pins_the_slice` — passed; зонды S2/C2 — КРАСНЫЕ; B-прогон: зерна стартуют через 1,4–3,3 с после бандла, «Свежесть снята» у зерён = 0 | PASS |
| FR-003 failed → ни одного зерна, журнал с причиной, код 17 | `scheduled.py:707-717` (запись `readiness_failed`, reason = все failures, `return EXIT_READINESS_FAILED`), `:54` `EXIT_READINESS_FAILED = 17` | `test_failed_train_verdict_blocks_all_three_grains` — passed (rc 17, сабпроцессы не стартуют — `pytest.fail`-ловушка, `reason` несёт stability); зонд A4 — КРАСНЫЙ | PASS |
| FR-004 CLI-флаг опционален; без него — прежний readiness | `src/cli.py:878-881` (`--readiness`); `:948-950`, `:1092-1094`, `:1191-1193` (проводка в 3 команды); `service.py:231-232` (`bundle_path is None` → прежний `check_readiness`) | `test_command_wires_the_bundle_flag_into_resolve_readiness` ×3, `test_without_a_bundle_the_command_keeps_its_own_probes` — passed; зонд S1 ×3 — КРАСНЫЙ; прежнее поведение ветки без флага доказано прогоном A на базе | PASS |
| FR-005 зерно с FAILED-бандлом → исключение готовности 17, версии нет | `cli.py:951-957`, `:1095-1101`, `:1194-1200` `raise CaptureRejected(readiness)`; `src/models/errors.py:61-69` `CaptureNotReadyError.exit_code=17` | `test_failed_bundle_verdict_passes_through_to_the_command_gate` (`exit_code==17`), `test_command_still_rejects_a_failed_verdict_after_resolve_readiness` ×3 — passed; зонд A3 ×3 — КРАСНЫЙ | PASS |
| FR-006 три зерна — один `as_of` | `readiness_bundle.py:125-136` (decision в бандле), `service.py:236-241`, `cli.py:959-962` (as_of из decision) | A/B: все шесть `meta.json` несут `as_of=2026-12-08T03:21:59` (пересчитано из файлов); `test_bundle_replaces_the_probes_and_pins_the_slice`; зонд RT3 — КРАСНЫЙ | PASS |
| FR-007 битый/отсутствующий бандл — внятный отказ, не тихий fallback | `readiness_bundle.py:168-191` `load_bundle` → `ReadinessBundleError` (`:36-39`, код 10); `service.py:236` | `test_missing_bundle…`, `test_broken_json…`, `test_foreign_schema…`, `test_missing_fields…`, wiring `test_broken_bundle_is_a_loud_error_not_a_silent_fallback` — passed (в тестах `check_readiness` подменён на `AssertionError` — fallback невозможен) | PASS |
| FR-008 бандл старее `--date3` → отказ давности (FR-019) | `readiness_bundle.py:194-207` `bundle_period_guard` → `StaleDataError` (код 12); `service.py:239` | `test_bundle_older_than_the_requested_period_is_stale`, `test_period_guard_*` (3) — passed; зонд A2 — КРАСНЫЙ | PASS |
| FR-009 `recorded_at` — момент своего шага, серверная шкала | `scheduled.py:659` (якорь `arrival.server_time_at_end`), `:670-679` `step_now()` (монотонная длительность); все `build_record` — `recorded_at=step_now()` (`:694`, `:703`, `:713`, `:727`, `:740`, `:752`, `:781`, `:793`, `:805`, `:817`) | `test_each_grain_record_is_written_at_its_own_step_moment` (3 момента различны, возрастают, моложе прихода), `test_failure_record_marks_the_moment_after_its_subprocess` — passed; зонд C3 — КРАСНЫЙ; A/B-журналы: A — три записи одним моментом 22:48:50, B — 23:32:56 → 23:41:17 → 23:42:16 | PASS |
| FR-010 правила и пороги не меняются, только кратность 3→1 | дифф `src/` — только 5 файлов; `check_readiness`/`src/db/freshness.py`/`src/config/settings.py` не тронуты; поезд зовёт тот же `check_readiness` с теми же настройками | `git diff --name-only cdb7b3a..6c44e44` (5 файлов src/); базовые 1129 тестов зелёные в полном прогоне; A/B-отпечатки совпали при одинаковых порогах (условия в заморозке: `AS_OF_WARN_HOURS=48`/`ERROR=72` подняты одинаково в A и B) | PASS |
| FR-011 отказ исключением → запись с причиной и кодом, зерна не стартуют | `scheduled.py:688-706` (`FinplanRunError` → `exc.exit_code`, прочие → 1, статус `readiness_failed`) | `test_train_readiness_exception_is_journaled_and_grains_do_not_start` — passed (`StaleDataError` → rc 12, запись с типом/причиной, сабпроцессы не стартуют) | PASS |
| FR-012 различимый статус «отказ готовности поезда» | `scheduled.py:694`, `:703`, `:713` `status="readiness_failed"` (`grain=None`, `capture_exit_code=None`) против `:727` `capture_failed` | `test_failed_train_verdict_blocks_all_three_grains` — passed (`status=="readiness_failed"`, `grain is None`, `capture_exit_code is None`) | PASS |

Edge-случаи спеки: битый бандл (FR-007) и период-гейт (FR-008) — юнит-тесты; позавчерашний бандл
вручную — подсказка CLI несёт «устаревший бандл — осознанный повтор старого среза»
(`cli.py:878-881`, проверено `test_command_offers_the_readiness_option_with_the_no_recheck_warning`);
`BALANCES_CAPTURE=0` → единый readiness всё равно один раз — механически: `check_readiness`
(`scheduled.py:677-686`) стоит до условий `_resolve_balances`/`_resolve_sales` (`:779`, `:802`).

### Критерии приёмки из спеки

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| SC-001 readiness-фаза ≈ одной readiness | PASS | Независимый пересчёт по логам: A 20:04 (9:33+5:02+5:29, границы «Подключение…» → «Готовность BI…» каждого зерна) → B 4:38 (01:25:45,013 → 01:30:23,301, «Подключение» → «Бандл готовности поезда записан»); «Свежесть снята» 3→1 |
| SC-002 отпечатки трёх зерён совпадают A/B | PASS | Пересчитано из `meta.json` обоих каталогов: summary `cdc152ac20ab…b3f7` (1093 строк), balances `85de2e67…94a3` (388 883), sales `69b98e0d…9f88` (110 272) — попарно равны и равны заморозке; `as_of=2026-12-08T03:21:59` во всех шести |
| SC-003 юнит-набор зелёный, число одно, skip назван | PASS | Полный прогон гейта: 1167 passed / 1 skipped / 0 failed (та же команда, что в заморозке/T014); skip — `tests/unit/test_ci_config.py:248` (bash-шим WSL rc=1, станционное, на CI не воспроизводится), подтверждён прогоном `-rs` |
| SC-004 FAILED блокирует все три зерна | PASS | `test_failed_train_verdict_blocks_all_three_grains` + `test_train_readiness_exception_is_journaled_and_grains_do_not_start` + wiring ×3; зонды A3/A4 — КРАСНЫЕ |

Мутационное зондирование (задача реализации, гейт проверяет сделанность): артефакт
`specs/009-unified-train-readiness/mutation-probing.md` — 12 зондов, все КРАСНЫЕ, симметричные ×3
внесены симметрично; сырой отчёт `tmp/ab/mutation_driver_report.txt` — 12/12 «зонд: КРАСНЫЙ (убит)»,
дерево восстановлено байтово. Артефакт соответствует заявлению.

### Ограничения утверждения

- `data_dependent`-набор не запускался (мандат гейта); число относится к `-m "not data_dependent"`.
- Единственный skip — `tests/unit/test_ci_config.py:248`: WSL-лаунчер `bash.EXE` на станции отвечает
  rc=1 без дистрибутива; на CI не воспроизводится. Появляется на любой станции с такой же bash-шим.
- Точечно прогнаны: три новых тест-файла (17+14+52), `test_ci_config.py -rs`; полный набор — один
  прогон. Длительность у гейта 57:47 против 39:46 у окна — та же станция под другой нагрузкой,
  число тестов то же.
- A/B-прогоны на живой BI гейтом НЕ перезапускались: перепроверены артефакты заморозки
  (`tmp/ab/{A,B}/meta.json`, журналы, логи) — отпечатки, тайминги фаз, recorded_at, счётчики строк.
  Прогоны read-only, publication off; свежесть BI на момент гейта не проверялась.
- Мутационные зонды не воспроизводились — проверены артефакт и сырой отчёт драйвера.

## must_fix

пусто

## Находки гейта (must_fix пуст — ниже решает родительская сессия/владелец)

1. **should_fix (документы, не код).** `specs/009-unified-train-readiness/tasks.md` (T016, последняя
   строка фазы) — галочка не закрыта: `- [ ] T016`, при этом заморозка (`docs/handoff/158-freeze.md`,
   «Финализатор окна») заявляет «T001–T016 все [x]», а коммит `6c44e44` тронул только freeze-файл.
   Несоответствие артефактов; REQ не задет. Закрыть галочку одной документной правкой (доказуемо не
   меняющей поведения) и дописать строкой в «Правки после PASS» этого вердикта.
2. **should_fix (число заморозки).** «Полные поезда: A 29:17 → B 16:38» — B 16:38 воспроизводится
   точно (01:25:38 → 01:42:16), A по тем же логам — 34:57 (00:48:23 → 01:23:20; от старта зерна 1 —
   34:29); 29:17 не выводится ни одной разумной границей приложенных логов. Число не входит ни в
   критерии приёмки, ни в REQ; метод отсчёта не описан. Исправить или описать метод при следующей
   редакции заморозки; в backlog не переносится гейтом (файл заморозки принадлежит окну).
3. **nit.** Untracked `tmp_pytest_base.txt` в рабочем дереве (служебный остаток T014) — вне предмета
   гейта, не тронут.

## deferred

пусто — находок, требующих переноса в `docs/backlog.md`/issue, гейт не сделал: обе should_fix
выше — документные, место им в этом вердикте и решении родительской сессии. Backlog-строка об
`ImportPathMismatchError` (`--ignore=tmp`) уже внесена окном (`docs/backlog.md`, коммит `12e7a83`).

## Правки после PASS

пусто

## Наблюдательные скрипты (гейт, шаг 3)

- `process-set-budget.mjs --gate .` — вывод пуст (норма).
- `posttool-check.mjs --gate . <20 изменённых файлов>` — вывод пуст (конфига
  `.agents/posttool-check.json` нет — молчание скрипта штатно).
- `task-spec-complete.mjs` — не звался: в инкременте task-spec-мандатов нет (маршрут полного SDD,
  `.specify/task-spec.active` отсутствует).
- «БРИФ НЕПОЛОН» / «ПРЕДОХРАНИТЕЛЬ ПРОЦЕССНОГО НАБОРА» — не raised ни одним скриптом.

## Архив

нет (круг 1 — первый)
