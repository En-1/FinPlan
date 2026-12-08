# Tasks: Единый readiness на поезд (М2)

**Feature**: specs/009-unified-train-readiness | **Окно**: 158 | **База**: origin/main cdb7b3a

Критерии приёмки (мандат окна 158; те же числа — в заморозке `docs/handoff/158-freeze.md`):

1. **A/B**: прогон с единым readiness против текущего кода на одном `as_of` — отпечатки трёх зерён
   совпадают (прогон без публикации; методика — `research.md` R7).
2. **Readiness-фаза поезда ≈ одна readiness**: суммарное время readiness трёх зерён сокращается с
   ~18 мин до ~6 мин (замер по логам тест-прогона; фактические тайминги и условия прогона — к
   заморозке).
3. **Журнал**: у записи каждого зерна фактический `recorded_at` (не один момент на три записи).
4. **Набор кода зелёный**: `.venv\Scripts\pytest.exe -m "not data_dependent"`; база 1 129/0/1; новое
   число (могло вырасти) фиксируется ОДНО — в tasks.md и заморозке; `skip` обязан быть назван.
5. **Тест**: вердикт FAILED блокирует все три зерна.

Мутационное зондирование — задача реализации со своим критерием приёмки (конституция, принцип X;
симметрия ×3 — `research.md` R8).

## Phase 1 — Foundational: сериализация бандла

- [x] T001 [P] Модуль `src/capture/readiness_bundle.py`: `readiness_to_json`/`readiness_from_json`
  (полнота `meta.json`: checks с facts, `decided_at`, `timeliness`, `overall`),
  `decision_to_json`/`decision_from_json` (политика, `as_of`, источник, `measured_at`,
  `limiting_tables`, `warnings`, `residual_gaps`, `freshness` 44 записей),
  `save_bundle`/`load_bundle` (`schema: 1`, несоответствие/битость = явный отказ),
  `DEFAULT_BUNDLE_PATH = "out/readiness-bundle.json"` (форма — `data-model.md`).
- [x] T002 Рефактор `src/capture/store.py`: блок `readiness` в `_meta_to_json`/`_meta_from_json` —
  через `readiness_to_json`/`readiness_from_json`; форма и байты `meta.json` не меняются (защита —
  контракт-тесты `tests/contract/test_capture_meta.py`, `test_capture_read_path.py`).
- [x] T003 [P] Тесты `tests/unit/test_readiness_bundle.py`: round-trip вердикта (facts, timeliness
  None/объект), round-trip решения (разрывы, предупреждения, freshness с None-vintage),
  `save`→`load` по файлу, симметрия формы с `meta.json` (тот же словарь), отказы: нет файла, битый
  JSON, чужая `schema`.

## Phase 2 — US1: поезд меряет готовность один раз, зерна принимают вердикт

- [x] T004 `src/capture/service.py`: `resolve_readiness(conn, probe_settings, thresholds,
  bundle_path=None, period_end=None)` — одна копия ветвления «бандл или пробы»: без пути —
  `check_readiness` как есть; с путём — `load_bundle`, свежесть = `decision.freshness`; период-гейт
  FR-008: `decision.as_of` старее `period_end` → `StaleDataError` (та же семантика, что
  FR-019/`decide_as_of`); FAILED не поднимает — блокировка остаётся в командах (существующий код).
- [x] T005 `src/cli.py`: опция `--readiness <path>` в `_capture_options` (подсказка предупреждает о
  неперепроверке свежести); три команды зовут `resolve_readiness` вместо `check_readiness`
  (проводка флага; FAILED-блок и коды возврата команд — без изменений).
- [x] T006 `src/capture/scheduled.py`: после прихода батча и `derive_period` — второй
  `get_connection`-блок: `check_readiness(conn, probe_settings, thresholds,
  period_end=period.date3)` ОДИН раз; запись бандла `save_bundle` (env `FINPLAN_READINESS_BUNDLE`,
  дефолт `out/readiness-bundle.json`); argv-билдеры `capture_argv`/`balances_capture_argv`/
  `sales_capture_argv` получают `readiness_path` и дописывают `--readiness` (симметрично всем трём).
- [x] T007 Тесты `tests/unit/test_scheduled_capture.py`: `_patch_run` подменяет
  `service.check_readiness` (вердикт passed + решение с заданным `as_of`);
  `check_readiness` вызывается РОВНО один раз на поезд; каждый argv сабпроцесса несёт `--readiness`
  с путём бандла; бандл-файл существует и несёт `as_of` поезда; поезд с `period_end=period.date3`
  (проверка аргумента вызова).
- [x] T008 Тесты `tests/unit/test_cli_readiness_wiring.py`: проводка `--readiness` в трёх командах —
  по исходнику/AST (паттерн `test_publish_wiring.py`: команды требуют живой BI) + `resolve_readiness`
  напрямую: бандл → пробы не зовутся (патч `check_readiness` падает при вызове), `as_of` из бандла,
  период-гейт поднимает `StaleDataError`; симметрия ×3: одинаковая правка всех трёх команд (мутация
  «флаг не передан» краснеет в трёх проверках).

## Phase 3 — US2: FAILED блокирует все три зерна

- [x] T009 `src/capture/scheduled.py`: `overall == "failed"` → запись журнала
  `status="readiness_failed"` с `reason` (список провалившихся проверок), `recorded_at` — момент
  отказа, код возврата `EXIT_READINESS_FAILED = 17`; отказ исключением готовности
  (`FinplanRunError` → его `exit_code`; прочее — код 1 и причина; конвенция `_safe_latest`:
  запись ценнее падения) — зерна не стартуют (критерий 5).
- [x] T010 Тесты `tests/unit/test_scheduled_capture.py`: FAILED-вердикт → ни один сабпроцесс не
  стартует (патч `subprocess.run` падает при вызове), журнал `readiness_failed` с причиной, rc 17;
  `StaleDataError` из `check_readiness` → журнал `readiness_failed`, rc 12, зерна не стартуют;
  `tests/unit/test_cli_readiness_wiring.py`: бандл с FAILED-вердиктом → `CaptureRejected`
  (код 17) в `resolve_readiness`-пути команды.

## Phase 4 — US3: recorded_at по факту шага

- [x] T011 `src/capture/scheduled.py`: серверные часы экстраполяцией — якорь
  (`arrival.server_time_at_end`, `time.monotonic()` в момент якоря), каждая запись журнала
  (успех/неудача каждого зерна, `readiness_failed`) получает момент фактического завершения своего
  шага (FR-009; research R5).
- [x] T012 Тесты `tests/unit/test_scheduled_capture.py`: три записи успешного поезда —
  `recorded_at` различны и монотонно возрастают (контроль `time.monotonic` патчем), запись об
  отказе зерна — момент после его сабпроцесса, а не момент прихода батча.

## Phase 5 — Зондирование, канон, A/B

- [x] T013 Мутационное зондирование (принцип X, критерий приёмки — сам список зондов): симметричные
  мутации ×3 (проводка флага в трёх командах), асимметричные в `resolve_readiness` (заменить
  `decision.freshness` на `()`, снять период-гейт, «FAILED не блокирует»), мутации round-trip
  бандла (уронить `facts`/`timeliness`, подменить `as_of`), мутация поезда (второй вызов
  `check_readiness`, «бандл не пишется», `recorded_at` снова один момент). Каждый зонд — красный;
  список зондов и результат — в заморозке. Выполнено: 12 зондов, все красные —
  `specs/009-unified-train-readiness/mutation-probing.md`.
- [x] T014 Канон юнит-набора: `.venv\Scripts\pytest.exe -m "not data_dependent"` зелёный; новое
  число зафиксировано ОДНО (база 1 129/0/1), `skip` назван (критерий 4). Итог: **1 167 passed /
  1 skipped / 0 failed** (`.venv\Scripts\pytest.exe -m "not data_dependent" -n auto`, 39:46;
  база 1 129 + 38 новых: 17 бандл + 14 проводка + 7 поезд); skip назван —
  `tests/unit/test_ci_config.py:248` (bash-шим станции найден, но не исполняет команды, rc=1).
- [x] T015 A/B-прогоны (критерии 1–2): прогон A — база cdb7b3a (worktree), полный поезд,
  publication off, каталоги/журнал в tmp; прогон B — новый код, те же env; сравнение `fingerprint`/
  `as_of` трёх зерён из `meta.json`; при расхождении — повтор A (дрейф данных, R7); тайминги
  readiness-фаз A (×3) и B (×1) по логам. Протокол — в заморозке. Выполнено 8.12 вечер:
  отпечатки трёх зерён из `meta.json` A и B совпали ПОЛНОСТЬЮ (cdc152ac20ab…/85de2e679c65…/
  69b98e0dced2…, строки 1093/388883/110272, as_of 2026-12-08T03:21:59 в обоих); readiness
  20:04 (9:33+5:02+5:29, ×3) → 4:38 (×1, бандл); полные поезда 29:17 → 16:38 (publication off).
  Логи: tmp/ab_run_A.log, tmp/ab_run_B.log; условия — docs/handoff/158-freeze.md.

## Phase 6 — Заморозка

- [ ] T016 Заморозка `docs/handoff/158-freeze.md` по `templates/handoff-template.md`: критерии 1–5
  одинаковыми числами, фактические тайминги и условия прогонов, список мутаций, канон числа,
  SHA реализации; коммит заморозки — последняя точка окна.

## Dependency graph

```
T001 → T002 → (T004, T006)
T003 ∥ T001/T002
T004 → T005 → T006 (поезд передаёт флаг)
T005, T006 → T007, T008
T009, T010 (после T006)
T011, T012 (после T006; независимо от T009)
T007–T012 → T013 → T014 → T015 → T016
```

MVP = US1 (T001–T008): фича даёт эффект без US2/US3, но приёмка окна требует все фазы (пачка
мандата едина).

## Параллельность

T001 ∥ T003 (модуль и его тесты пишутся одновременно после фиксации формы `data-model.md`);
T011 не зависит от T009 (разные блоки `run()`).
