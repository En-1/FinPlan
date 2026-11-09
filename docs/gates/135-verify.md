# Вердикт гейта — фича `007` «Выгрузка товарных остатков (grain balances)»

> Файл живёт в `docs/gates/<NNN>-<gate>.md`, где `<gate>` = `verify` | `review`.
> Круги **дописываются сверху**, прошлые сохраняются дословно — расхождение записей фиксируется, а не
> редактируется. Незакоммиченный вердикт не существует.

## Круг 1 — АКТУАЛЬНЫЙ ВЕРДИКТ

verdict: **FAIL**
commit: `3f19036`
base: `07fb9e4`
предыдущий круг: нет (круг 1)
gate: `/speckit-verify` → субагент verify (инкремент 07fb9e4..3f19036), один прогон
run: 2026-11-09 (вечер), область — инкремент `07fb9e4..3f19036`
вне предмета: нет — все коммиты диапазона суть артефакты фичи и её гейт-цикла
(`dc3b3f2` — вердикт review круга 2; `e16d67f` — промежуточная заморозка волны 1; `b659a98`,
`5b1be89` — волна 1; остальные — spec/plan/tasks/src/docs фичи)
suite: `1007 passed / 0 failed / 0 errors / 1 skipped` — команда
`.venv/Scripts/pytest.exe -m "not data_dependent" -n 8 -v` (полный сет той же выборки, 31:50;
collect-only той же машиной: 1060 collected / 52 deselected). Каноническая форма `-n auto`
запускалась дважды и оба раза не завершилась в практическом окне гейта (~15 мин: хвост — live-тесты
свежести по всему реестру, включая новые bal-пары), до остановки ни одного FAIL не показано; итог
взят из завершённого прогона идентичной выборки. Числа совпали с заморозкой (1007/0/1).
Линт и типы: `ruff check src tests` — **3 ошибки**; `mypy --strict src` — **10 ошибок**
(база `07fb9e4` проверена в worktree тем же интерпретатором: **0 ошибок**, т.е. все 10 внесены
инкрементом). `scripts/ci/check.sh` (ruff + mypy --strict — Definition of Done,
`docs/process/testing-baseline.md`) — красный.

### Ограничения утверждения

- `data_dependent`-набор (52, вкл. `tests/integration/test_balances_fd.py` и FP-регрессию
  `430 285 / 16 958 810,72`) гейтом не прогонялся — это набор данных, MR не гейтит; сверка с эталоном
  1С (FR-011) и первый поезд (приёмка FR-012) — окно приёмки (T015).
- `1 skipped` — существующий скип, не из фичи (по заморозке — не про окно 135).
- Числа замеров (430 285 строк; 84 036 vintages `ТоварыНаСкладах2.Итоги`; 31 vintage
  `ТоварыВПути.Итоги`) сверены документально — spec/заморозка/note реестра совпадают дословно;
  против живого BI гейтом не пересчитывались (данные движутся, повторный замер дал бы другое число;
  первичный замер — задача реализации, FR-004).
- Точечно (не полным прогоном) проверялись: дифф контракта (аддитивность), дифф
  `fingerprint.py`/`model.py` (payload существующих grain), блок `bal` реестра, AdmDeleted-снимок —
  чтением кода + прогоном 63 тестов трёх файлов; FR-трасса — прогоном поименованных тестов и
  сверкой адресов.

## must_fix

1. `src/capture/service.py:436` (импорт `:54`) — **NameError на пути отказа INV-B4**: `raise
   CaptureValidationError(...)` — имя в `service.py` не импортировано (класс определён в
   `src/capture/validate.py:28`; `cli.py:915/1067` импортирует его правильно). Сегодня путь
   недостижим (свёртка и счётчик согласны), но именно эта проверка — «вторая точка против рассинхрона
   будущих правок»: при первом реальном рассогласовании `zero_mass_rows` захват упадёт с `NameError`
   вместо типизованного отказа — потеря списка нарушений, `rejection_summary` (`cli.py:1100`)
   недостижим, обработчики `except CaptureValidationError` не сработают. Нарушен FR-005
   (поведение при отказе — контракт §6–§7). Фикс: добавить в импорт `:54` и снять неиспользуемый
   `CaptureInvalidError` из `:57` (он же F401 ниже).
2. `mypy --strict src` — **10 ошибок, база чистая** (CI `check.sh` красный, push `src/` сломает
   пайплайн). Все — следствие расширения типов `channel/analytic_group_*: str → str | None`
   (`src/capture/model.py:126-128`) без адаптации сигнатур потребителей:
   `src/capture/validate.py:137` (`_sample`), `src/capture/service.py:255`
   (`unresolved_group_codes`), `src/transform/report_from_capture.py:105-107, 142-143`,
   `src/reconcile/launch_reconcile.py:128` (×2). Поведение в рантайме не меняется (проверок нет —
   это аннотации), но Definition of Done нарушен.
3. `ruff check src tests` — 3 ошибки: `src/capture/service.py:57` F401 (`CaptureInvalidError`
   не используется — хвост п.1), `tests/unit/test_balances_grain.py:11` F401 (`SimpleNamespace`
   не используется), плюс F821 из п.1. Косметика — чинится той же волной.

## deferred

- `tests/unit/test_admdeleted_gate.py:31-32` — дубль строки
  `УстановкаМестаХраненияСерийНоменклатуры.Товары` в `frozenset` (безвредно — множество
  дедуплицирует; замер снимка 5 таблиц корректен). → `docs/backlog.md`, косметика.
- Полный прогон канонического набора кода с live-хвостом свежести занимает ~32 мин
  (`test_freshness_live` обходит весь реестр, фича добавила bal-пары; `-n auto` в двух сессиях гейтов
  не доехал до конца в практическом окне). Предложить владельцу решение (маркер live-тестов /
  перенос в `data_dependent` меняет канон — решение владельца). → `docs/backlog.md`, процесс.

## Правки после `PASS`

пусто (вердикт FAIL; после волны правок — круг 2 на новом SHA).

## Критерии приёмки из спеки

| Критерий | Итог | Чем подтверждён |
|---|---|---|
| FR-001 только товарные блоки единого запроса | PASS | `src/extract/sources/goods_balances_src.py:4-6, 115-361` (только товарные секции, 11 UNION ALL); `test_balances_grain.py` 26 passed; Б1 `docs/calc-assumptions.md:589` |
| FR-002 ЗЗ-выходы не выгружаются | PASS | шапка `goods_balances_src.py:4-6` (секция ЗЗ не переводится); инверсный тест `test_fold_balances_skips_foreign_sources_with_counter` passed; счётчик `skipped_sources` (`balances_grain.py:63-66`) |
| FR-003 зерно таб2 + меры шт/масса | PASS | `model.py:180-190` `balances_key`; `balances_grain.py:29-48, 69-103` (fold, no «шт>0»-фильтра); `test_to_capture_row_balances_field_semantics`, `test_balances_key_distinguishes_wh_type`, `test_fold_*` — passed |
| FR-004 ТипСклад/ТипСкладОст по единому запросу | PASS | `goods_balances_src.py:374` (таб2-гейт опт-дерево/направление), `:56-58` (НБ-параметры); замер 430 285/16 958 810,72 в note реестра (`source_registry.py` bal) — сверка документальная, см. ограничения |
| FR-005 контракт аддитивно + payload существующих не меняется + поведение при отказе §6–§7 | **FAIL** | Аддитивность: PASS — `git diff 07fb9e4..3f19036 -- docs/contracts/` = §3 строка `balances` + новый §4.6 + дописанное предложение в §9 (правила summary/detail не тронуты). Payload: PASS — `_FIELDS` не тронут, `row_to_line` по умолчанию прежний, `fingerprint` для summary/detail байт-в-байт прежний (`fingerprint.py:63-126`); `test_existing_grain_fingerprint_regression_after_fields_for`, `test_fields_for_balances_is_own_set` passed; весь сьют 1007/0/1. Отказ: **FAIL** — `service.py:436` NameError (must-fix №1): путь отказа INV-B4 не выдаёт типизованную ошибку с нарушениями |
| FR-006 производные разрезы не дублируются | PASS | `BALANCES_FIELDS` без производных (`fingerprint.py:66-80`), `channel/analytic_* = None` (`balances_grain.py:33-35`); live-проверка зависимости — приёмка (по spec) |
| FR-007 as_of + реестр свежести | PASS | `source_registry.py` блок bal: 6 фактовых + 2 справочника, 2× `upsert_aggregate` с замерами в note (100% AdmUpdated>AdmInserted, 84 036 / 31 vintages); `service.py:125-131` состав источников по grain; `test_source_registry.py` 10 passed; `test_freshness_live` — зелёные в полном сьюте |
| FR-008 11 параметров резолвлены | PASS | `resolved_params.py` (+9), `goods_balances_src.py:56-58`; `test_goods_balances_params_order` passed; Б7 (&ДЖерум) — ⚠️ до подтверждения владельцем, прецедент T040, зафиксировано в `calc-assumptions.md:595` (легально по spec: «либо TODO-запросом… вопросом владельцу») |
| FR-009 AdmDeleted-гигиена симметрична 133 | PASS | WHERE-фильтры `goods_balances_src.py:148, 155, 165, 185, 348`; счётчики наблюдаемости `adm_deleted_counts` `:408-421`; снимок +5 таблиц (`test_admdeleted_gate.py:26-31`); `test_admdeleted_gate.py` 27 passed |
| FR-010 ретенция отдельным правилом | PASS | `retention.py:35` `balances: 6` (консервативно = `detail` до замера, §9 контракта); `test_retention_limit_for_balances_is_conservative_until_measured` passed |
| FR-011 rowdiff-сверка с 1С | PASS | `scripts/rowdiff_balances.py` (128 строк, `py_compile` OK, планка ≥99,8% в коде); live-сверка — окно приёмки (T015), по spec это REQ приёмки, не инкремента |
| FR-012 расписание поездом после основного слепка | PASS | `scheduled.py:53` EXIT_BALANCES_FAILED=32, `:259` balances_ok/failed, `:519-529` argv `capture-balances` без периодов; `cli.py:1037` команда; `test_resolve_balances_default_off_manual_on_schedule`, `test_balances_capture_argv_has_no_periods` passed; первый поезд — приёмка |
| FR-013 реестр допущений тем же коммитом | PASS | `docs/calc-assumptions.md:585-595` (Б1–Б7), коммит `cb87ae8` в диапазоне |
| INV-B1..B4 | PASS (B-путь отказа — см. FR-005) | `validate.py:80-114` (B1 `:84`, B3 `:105`, B4 `:113`), B2 через `checksums` + `assert_valid` (`service.py:424-431`); все 26 тестов файла passed |
| Канон сьюта = заморозке | PASS | 1007 passed / 0 failed / 1 skipped живым прогоном; deselected 52 collect-only (1060 collected) |
| Линт/типы (DoD, CI check.sh) | **FAIL** | ruff 3 ошибки; mypy --strict 10 ошибок vs 0 на базе — must-fix №2/№3 |

## Архив

нет (круг 1).
