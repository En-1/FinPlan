# Вердикт гейта - окно `121` (E) «наблюдаемость чистоты»

## Круг `1` - инкрементальный вердикт

verdict: **PASS**
commit: `2536db6f7cc9bb37f2a356102e736b4579419887`
base: `882bec5d8e454aa63c76e09b494dae4f7f9e26c7`
предыдущий гейт: нет (первый круг)
gate: `/speckit-review` - бюллетень `code-reviewer` (GLM-5.3 / medium), **круг** прогона, не результат итерации
run: 2026-11-02, диапазон - инкремент `e397d25..2536db6` (в диапазон попадает только предметный
коммит `2536db6`; `e397d25` - чужой docs-коммит расписаний, лежит в базе и не ревьюился)
до гейта: нет
suite: контроль - предметные файлы (`test_mass_fine_observability.py test_capture_read_path.py
test_publish_payload.py`) - **49 passed**; полный процессный набор на этом же SHA - по заморозке
`121`: **906 passed / 0 failed / 1 skipped, 49 deselected** (20:28; skip назван - WSL-зависимость
`test_run_batch_script_fails_before_the_run_on_empty_credentials`, та же на Windows-станции,
что и в 120). `ruff check src tests` - чисто; `mypy --strict src` - 82 файла без ошибок (заморозка).

### Отказы от подтверждения

- Полный процессный набор самим ревью не перегонялся (лимит прогона сессии; в контрольном
  прогоне предметных файлов - 49/49) - числа взяты из заморозки на том же SHA.
- Чтение живого регистра BI/сервиса не выполнялось: путь чтения подтверждён юнит-тестами на
  `FakeRow`/`MockTransport`, схема соседнего контура (`capture_batch.checksum_mass_fine_g`,
  pos 14, nullable) - `describe_table` из заморозки `verify`.
- Мутационное зондирование - задача реализации со своим критерием, ревью его не считает.

Границы ревью = границы мандата: `src/capture/{validate,store,db_reader,service,model}.py`,
`tests/**`, `docs/calc-assumptions.md`, `docs/contracts/capture-register-v1.md`.

## must_fix

Нет. Диф чист: багов и логических расхождений с мандатом не найдено, секретов нет, границы
файлов соблюдены, контракт только additive.

## should_fix (→ backlog, окно не грузит: вердикт - PASS)

1. `tests/unit/test_mass_fine_observability.py` (db_reader-группа) - нет теста «объявленный
   ноль выживает чтение из диагностики»: `db_reader.py:181` (`c.get("mass_fine_g") or 0`)
   сегодня даёт `declared=True` для строки `"0.000"` (publisher пишет `normalize()` -
   всегда строка), но поведение держится на истинности непустой строки; фикс-тест
   `diagnostics(checksums_by_source={..., "mass_fine_g": "0.000"})` → `mass_fine_declared is True`
   застраховал бы центральную пару окна «не объявлена ≠ ноль» на этом пути от рефакторинга.
   Соседний тест «declared zero» есть только в INV-5-группе.
2. `src/capture/store.py:104-107` - обязанность «повторная запись ретенцией оставляет
   legacy-версию legacy» заявлена в комментарии, но не прикрыта тестом: при повторном
   `save` прочитанной legacy-meta ключ `sum_mass_fine_g` должен остаться отсутствующим
   (сейчас так и есть - ключ опускается при `mass_fine_declared=False`; тест
   round-trip c `del` + повторный `save`/`latest` зафиксировал бы это).

## nit

3. `src/capture/db_reader.py:241-242` - `zero_mass_rows` для версий, прочитанных из регистра,
   равен `0` до обновления publisher и этим неотличим от честного нуля; конвенция та же, что
   у трёх существующих счётчиков (`.get(...) or 0`), ограничение названо в комментарии
   (`publisher.py` вне границы окна) и в заморозке - закрыть при обновлении publisher,
   отдельного действия не требует.
4. `tests/unit/test_mass_fine_observability.py:46-59` - пересборка `CaptureMeta` через
   `type(base)(**{**base.__dict__, ...})` хрупка к переходу датакласса на `slots`;
   функционально корректно (suite зелёный), стиль - вопрос будущего окна тестов.

## Правки при `PASS`

Нет - при PASS не правится ничего.

## Критерии приёмки по сути

| Критерий | Итог | Как подтверждён |
|---|---|---|
| 1. store/db_reader: `sum_mass_fine_g` восстановится при чтении, не 0; legacy-версии читаются без отказа | PASS | `store.py:104-107,177-180` (`.get`, `mass_fine_declared=False`, сумма `Decimal(0)`, не `None`); `db_reader.py:181-182,187-195` (диагностика + колонка `checksum_mass_fine_g` с NULL-веткой); тесты `test_store_reads_legacy_meta_json_without_the_measure`, `test_db_reader_reads_legacy_diagnostics_without_mass_fine_as_absent`, `test_db_reader_fallback_total_carries_the_mass_fine_column` |
| 2. INV-5 проверяет расхождение по чистоте (симметрично штукам/массе), отказ называет меру | PASS | `validate.py:208-213` (`fine_mismatch` только при `mass_fine_declared`, объявленный ноль проверяется как значение); тесты `test_inv5_rejects_substituted_mass_fine_sum` ( «чистота» в тексте отказа), `test_inv5_rejects_declared_zero_when_rows_carry_fine`, `test_inv5_skips_mass_fine_for_legacy_versions` |
| 3. Паспорт несёт меру и счётчик А3; payload строк захвата не меняется | PASS | `service.py:302` (`zero_mass_rows=len(massless)` - тот же список, что у предупреждения: одно правило в одном месте), `service.py:334-337` (`mass_fine_g` строкой либо `null` для legacy); диф не трогает построение строк; `fingerprint.py`/`publisher.py` вне дифа |
| 4. `calc-assumptions`: п.2 снят, П4/П5/П8 подтверждены, счётчик 186/151→189/148 сходится | PASS | 3 строки переведены в «подтверждено» (П4, П5, П8), п.2 «СНЯТО окном 121», П10 остаётся допущением с пометкой об А3 - арифметика 186+3=189 / 151-3=148 верна |
| 5. Контракт `capture-register-v1.md` - только additive | PASS | диф контракта: строка `zero_mass_rows` в таблице метаданных + датированное дополнение от 2026-11-02; ни одного удаления/изменения существующего текста; семантика «NULL/нет ключа = не объявлена, не ноль» совпадает с кодом |
| 6. Границы и контроль-мандат | PASS | диф ограничен разрешённым списком (`.specify/task-spec.active` - маркер по правилам маршрута task-spec); секретов нет; принцип I соблюдён явно (маркер `mass_fine_declared` вместо тихого нуля, «не объявлена» в тексте отказа, `null` в паспорте), принцип V - документированный publisher-пробел (nit 3) вместо скрытого |

Контрольный прогон предметных тестов гейтом: 49 passed на `2536db6` (2026-11-02).
