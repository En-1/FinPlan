# Вердикт гейта — окно `121` «наблюдаемость чистоты» (нарезка E, task-spec)

> Маршрут task-spec: `spec.md` нет, предмет — мандат `docs/task-spec-fineness-observability.md`
> (6 критериев приёмки). Шаблон — `templates/gate-verdict-template.md`.

## Круг 1 — АКТУАЛЬНЫЙ ВЕРДИКТ

verdict: **PASS**
commit: `2536db6f7cc9bb37f2a356102e736b4579419887` (прогон — на HEAD `eef9aa9`; `eef9aa9` = `2536db6` + только `docs/handoff/121-freeze.md`, `src/**`/`tests/**` совпадают байт-в-байт)
base: `e397d25` (непосредственный предок; предмет — ровно изменения коммита `2536db6`)
предыдущий круг: нет — круг 1
gate: `/speckit-verify` → субагент verify (вложенный субагент verifier из субагента недоступен — трасса REQ→код→тест собрана гейтом напрямую; эскалаций нет), один полный прогон
run: `2026-11-02`, область — инкремент `e397d25..2536db6` (10 файлов: 5×`src/capture/`, 2 теста, 2 документа, маркер `.specify/task-spec.active`)
вне предмета: `e397d25` «docs: режим расписаний — еженедельно по вторникам…» — лежит в диапазоне заморозки `882bec5..2536db6`, но не в предмете; гейтом не проверялся и в диф не входил
suite: `906 passed / 0 failed / 0 errors / 1 skipped` — команда `.venv/Scripts/pytest.exe -m "not data_dependent" -n auto -q` (1301.69s, exit 0); deselected `49` — `.venv/Scripts/pytest.exe -m "not data_dependent" --collect-only -q` → `907/956 tests collected (49 deselected)`; вход окна `894/0/1 + 49` (заморозка, мандат) → рост `+12` = ровно 12 новых тестов `tests/unit/test_mass_fine_observability.py`; линт и типы — гейтом первой рукой: `ruff check src tests` → `All checks passed!` (exit 0), `mypy --strict src` → `Success: no issues found in 82 source files` (exit 0)

### Ограничения утверждения

- `data_dependent`-набор (49) не гонялся — вне канона окна (канон задан мандатом).
- Единственный skip — `tests/unit/test_ci_config.py::test_run_batch_script_fails_before_the_run_on_empty_credentials` (WSL-лаунчер без дистрибутива на Windows-станции; разобран окном 120, на Linux CI зелёный). Тот же skip, что на входе; новых нет.
- Полный прогон на этой станции длится ~22 мин: первая попытка гейта была оборвана таймаутом оболочки (1200 с) без результата, зачтён один полный завершённый прогон — числа выше из одной команды.
- Точечно (вне полного прогона): `tests/unit/test_mass_fine_observability.py` + `tests/unit/test_capture_read_path.py` с `-v` — 28 passed / 0 failed (имена в трассе ниже).
- Схема БД: `capture_batch.checksum_mass_fine_g` — numeric(28,3), nullable YES, pos 14 (describe_table `app_fin_plan_db`) — первая рука, не со слов заморозки.
- Мутационное зондирование новых веток INV-5 не входило критерием в мандат — гейтом не проверялось; прикрытие INV-5 мутациями остаётся по прецеденту от 2026-08-26.

## must_fix

- `docs/task-spec-fineness-observability.md` — замечание наблюдательного скрипта `task-spec-complete.mjs --gate`: «БРИФ НЕПОЛОН» (нет в требуемом формате: шапка `**Номер окна:**` без буллета, разделы `## Состав пачки`, `## Откуда читать`, строка `**База инкремента:**` без буллета; содержание в мандате есть — под другими заголовками: «Предмет и границы», «Источники данных», буллеты шапки). По контракту гейта замечание не блокирует PASS, но обязано быть устранено до MR (docs-only правка под `templates/task-spec.md`).

Иного блокирующего нет.

## deferred

- Д3 (нарушение `0 ≤ fine ≤ qty`) — вне окна по мандату, ждёт явного решения владельца; зафиксировано мандатом («НЕ входит») и заморозкой 121.
- `zero_mass_rows` в `source_diagnostics` со стороны publisher — publisher вне границы мандата (`fingerprint.py`/`publisher.py` не трогать); db_reader читает счётчик `.get`-конвенцией (пока 0), начнёт восстанавливаться, когда publisher начнёт слать. Зафиксировано заморозкой 121 («НЕ СДЕЛАНО»); отдельной записи в `docs/backlog.md` не требует — поведение корректно и до включения.

## Правки после `PASS`

пусто.

## Критерии приёмки из мандата

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| 1. Круговой store→db_reader: `sum_mass_fine_g` восстановлен при чтении (не 0); legacy без поля читается без отказа | PASS | Тесты: `test_store_round_trip_restores_mass_fine_and_zero_mass_counter` (meta.json несёт `"5.850"`, чтение → `Decimal("5.850")`, `mass_fine_declared=True`); `test_store_reads_legacy_meta_json_without_the_measure` (ключи удалены → `declared=False`, сумма 0, без отказа); `test_db_reader_restores_mass_fine_from_diagnostics` (`checksums_by_source.mass_fine_g` → 447170.610); `test_db_reader_reads_legacy_diagnostics_without_mass_fine_as_absent`; `test_db_reader_fallback_total_carries_the_mass_fine_column` (колонка → 7.775 / NULL → `declared=False`). Код: `store.py:106-109,178-181`, `db_reader.py:60,179-180,194-199`. Схема подтверждена describe_table (nullable). SELECT-зонд `test_the_query_does_not_mention_columns_that_do_not_exist` расширен на `checksum_mass_fine_g`. Все — PASSED |
| 2. INV-5 ловит расхождение по чистоте (подмена суммы → отказ) | PASS | `test_inv5_rejects_substituted_mass_fine_sum`: объявлено 9.999 при факте 5.850 → `["INV-5"]`, сообщение называет меру «чистота»; симметрия полная: честная сумма → `[]`, объявленный ноль при факте → `INV-5` (`test_inv5_rejects_declared_zero_when_rows_carry_fine`), legacy `declared=False` → `[]` (`test_inv5_skips_mass_fine_for_legacy_versions`). Код: `validate.py:212-213,219` (`fine_mismatch`), диагностика — `:221-228`. PASSED |
| 3. Паспорт несёт чистоту; счётчик А3 в метаданных; payload строк не изменился | PASS | `test_passport_carries_mass_fine_and_zero_mass_counter` (`mass_fine_g == "5.850"`, `zero_mass_rows == 2`); `test_passport_names_legacy_absence_as_null_not_zero` (legacy → `None`, не `"0"`/`"None"`). Счётчик: `service.py:302` (`len(massless)` — тот же список, что warning `:224`), `model.py:314`, `store.py:94,161`, `db_reader.py:244`, паспорт `service.py:334`. Payload строк: диф `store.py` — только `_meta_to_json`/`_meta_from_json` (метаданные), запись строк не тронута; блок warning `service.py:224-232` вне дифа; `fingerprint.py`/`publisher.py` в дифе отсутствуют. Контрпример-основа: поведение «масса остаётся 0 в payload» не изменилось — статус П10 в реестре сохранён «допущение» |
| 4. `calc-assumptions` п. 2 закрыт; П4/П10 тем же коммитом, что код | PASS | `git show 2536db6` включает `docs/calc-assumptions.md` тем же коммитом, что `src/**`. П. 2 таблицы дыр — «**СНЯТО окном 121**…»; П4/П5/П8 → «подтверждено» (ссылка: окно 121, escalation 30.10 №2; П5/П8 — те же строки, что перечислены в дыре №2 колонкой «Раздел / строка»); П10 дополнена счётчиком, статус «допущение» сохранён. Счётчик шапки 186/151 → 189/148: ровно +3 переведённых (П4/П5/П8), итог 337 неизменен — арифметика сходится |
| 5. Контракт `capture-register-v1.md` — только additive, тем же окном | PASS | Диф `docs/contracts/capture-register-v1.md` в `2536db6`: +1 строка таблицы метаданных (`zero_mass_rows`) +1 абзац (три меры контрольных сумм; правило чтения legacy: отсутствие ключа / NULL — «мера не объявлена», не ноль; объявленный ноль проверяется). Удалений и переименований нет — обратная совместимость; тем же коммитом, что код |
| 6. Вердикты на одном SHA; числа названы; вход 894/0/1 + 49 deselected | PASS (часть verify) | Числа названы (см. suite): 906/0/0/1 + 49 deselected, рост +12 = 12 новых тестов ровно; вход 894/0/1+49 сверен с заморозкой и мандатом. Этот вердикт — verify на `2536db6`; `121-review` — отдельный гейт, на момент подписания не запускался, его PASS требуется отдельно на том же SHA |

### Трасса: границы и контроли

- Граница файлов мандата соблюдена: все 10 файлов дифа — `validate.py`, `store.py`, `db_reader.py`, `service.py`, `model.py` (миграция схемы meta), `tests/**` (2), `docs/calc-assumptions.md`, `docs/contracts/capture-register-v1.md` + маркер `.specify/task-spec.active` (инфраструктура guard-src). Прочее `src/**` не тронуто; `fingerprint.py`/`publisher.py` в дифе отсутствуют.
- Д3 вне окна: в дифе нет проверки `0 ≤ fine ≤ qty` — только checksums-ветка INV-5.
- Чужой коммит `e397d25` (режим расписаний) в предмет не входил и гейтом не оценивался.

## Замечания наблюдательных скриптов (CLI `--gate`, шаг 3 гейта)

- `task-spec-complete.mjs --gate . docs/task-spec-fineness-observability.md` → «БРИФ НЕПОЛОН» (см. must_fix — не блокирует, устранить до MR).
- `process-set-budget.mjs --gate .` → пусто (норма).
- `posttool-check.mjs --gate . <10 изменённых файлов>` → пусто (норма).

## Архив

нет — круг 1 первый.

## Что обязан перепроверить человек

- Семантику legacy в паспорте и БД: «мера не объявлена» (`null`/`declared=False`) vs «объявлен ноль» — гейт подтвердил тестами, но право закрепить эту семантику за контрактом v1 остаётся за владельцем контракта (соседний контур F8.4 пишет ту же колонку).
- Прогон полного набора длился ~22 мин на станции — при MR полезно взглянуть на время CI; первый запуск гейта был оборван таймаутом оболочки (без результата), зачтён завершённый.
- `121-review` на том же SHA `2536db6` — до приёмки окна.
