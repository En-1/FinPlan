---

description: "Задачи фичи 003 — единый момент данных (as_of)"
---

# Tasks: Единый момент данных (`as_of`) — согласованность вместо свежести

**Input**: Design documents from `specs/003-edinyj-moment-as-of/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/)

**Tests**: включены — спека требует их прямо (SC-008 «оба случая покрыты автотестом», FR-024,
SC-002 идемпотентность, SC-003 grep-проверка).

**Organization**: по user stories из spec.md (US1…US8), чтобы каждую можно было довести и проверить
независимо.

> **Статус на 2026-08-04 15:25:** `[x]` — сделано, `[~]` — сделано, но вывод/формулировка исправлены по
> итогам гейтов (см. `spec.md` → «Что осталось открытым» и `docs/data-freshness.md` → разделы с пометкой
> «ИСПРАВЛЕНО»). Фича **не закрыта**: T059 — блокер, требующий решения владельца.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: можно выполнять параллельно (разные файлы, нет зависимости от незавершённых задач)
- **[Story]**: к какой user story относится (US1…US8)

## Path Conventions

Single project: `src/`, `tests/` в корне репозитория (как этапы 1–2).

---

## Phase 1: Setup

**Purpose**: подготовка без изменения расчёта.

- [x] T001 Зафиксировать замер Δ «ДО» по `src_Остатки`, `src_ОстаткиНепр`, `src_ОстатокПланов` относительно 1С-golden и дописать его в `docs/data-freshness.md` (новый подраздел «Замер Δ до/после фичи 003»), указав `as_of` каждой таблицы на момент замера — FR-028
- [x] T002 [P] Добавить пороги устаревания в `src/config/settings.py`: `load_as_of_thresholds()` → `AsOfThresholds(error_hours=24, warn_hours=12)` из env `AS_OF_ERROR_HOURS` / `AS_OF_WARN_HOURS` — FR-018
- [x] T003 [P] Добавить `REQUEST_BALANCES_SOURCE` (`itogi` по умолчанию) и оставить `PLAN_BALANCES_FROM_DOCS` в `src/config/resolved_params.py` с комментарием-ссылкой на research §4/§6

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: реестр источников, модели и модуль свежести — без них ни одна история не делается.

- [x] T004 Создать `src/models/freshness.py`: `SourceKindClass`, `AsOfPolicy`, `SourceFreshness`, `AsOfDecision`, `PropagationResult` — по [data-model.md](data-model.md)
- [x] T005 Создать `src/models/errors.py`: `FinplanRunError` и подклассы `FreshnessError`, `StaleDataError`, `InvariantError`, `FreshnessChangedError` с кодами возврата 2/3/4/5
- [x] T006 Создать `src/config/source_registry.py`: `SourceTable`, `PropagationPair`, полный реестр (16 fact + 10 dimension) и 5 пар доезда — по [contracts/source-registry.md](contracts/source-registry.md)
- [x] T007 [P] Тест `tests/unit/test_source_registry.py`: полнота реестра (grep `bigsoft5_bi_storage.dbo.[…]` по `src/**/*.py` ⊆ реестр и наоборот), уникальность имён, `dimension ⇒ in_as_of is False`, пары ссылаются на таблицы реестра, `Резервирование.Итоги` отсутствует и в реестре, и в `src/` — SC-003, FR-006
- [x] T008 Создать `src/db/freshness.py`: `snapshot(conn, registry) -> tuple[SourceFreshness, ...]` (по одному `SELECT MAX(AdmInserted)` на таблицу + одно `SYSDATETIME()`), `decide_as_of(freshness, policy, cli_as_of, thresholds, period) -> AsOfDecision`, `recheck(conn, registry, freshness_start) -> None|raise FreshnessChangedError`
- [x] T009 [P] Тест `tests/unit/test_freshness.py`: `as_of = MIN(fact)`; dimension не влияет; `vintage=None` у fact → `FreshnessError`; `cli_as_of` новее `MIN(fact)` → `FreshnessError`; порог отказа → `StaleDataError`; порог warn → предупреждение; `as_of` старше `period.date3` → `StaleDataError`; `latest` → `as_of is None` + пометка; предупреждение FR-031 при ограничивающей таблице суточной каденции

---

## Phase 3: User Story 1 — Отчёт на один объявленный момент (P1)

**Goal**: `as_of` вычисляется, применяется как отсечка во всех блоках, прогон идемпотентен.

**Independent Test**: два прогона с одним `--as-of` дают идентичный результат; в артефактах есть `as_of`
и таблица свежести.

- [x] T010 [US1] Добавить в `src/cli.py` опции `--as-of`, `--policy` (`strict`/`latest`), `--as-of-error-hours`, `--as-of-warn-hours` и шаги «snapshot → decide_as_of» в `build-report` и `extract-and-reconcile`; ошибки маппить в коды возврата
- [x] T011 [US1] Расширить `RunMetadata` в `src/models/run_metadata.py` полями `as_of_decision`, `propagation`, `freshness_end`, `result_valid` — FR-015
- [x] T012 [US1] Провести `as_of` через `src/transform/sources.py::build_tab(conn, period, as_of)` и `src/transform/context.py::load_context(conn, tab, as_of)`
- [x] T013 [P] [US1] Отсечка `AdmInserted <= ?` в `src/extract/sources/requests_src.py` (B3/B4/B5) — сохранить существующие `AdmDeleted IS NULL`
- [x] T014 [P] [US1] Отсечка в `src/extract/sources/fact_plan.py` (B1/B2)
- [x] T015 [P] [US1] Отсечка в `src/extract/sources/corrections_src.py` (B7)
- [x] T016 [P] [US1] Отсечка в `src/extract/sources/balances_src.py` (B6) — все CTE (`rez`, `kamap`, `rzm`, `zt`, `netto`) и внешние join'ы
- [x] T017 [P] [US1] Отсечка в `src/extract/sources/plan_balances_src.py` (B9a/B9b) — включая CTE `fdp`
- [x] T018 [P] [US1] Отсечка в модулях этапа 1 (команда `extract-and-reconcile`), где читаются **фактовые** таблицы: `src/extract/{plans,requests,corrections,reservations,turnovers,balances}.py` + `as_of` проведён в саму команду. Модули `{nomenclature,hierarchies,contractor_warehouse,contractor_warehouse_attrs,shish,fact_plan_date}.py` отсечки **не получают** осознанно: они читают только справочники-измерения, к которым отсечка по решению дизайна не применяется (`SourceTable.cutoff`, research §1) — она не улучшила бы согласованность баланса, зато могла бы тихо подменить атрибут на `NULL` в `LEFT JOIN`. Снимки `ОстаткиЗаявок.Итоги`/`ОстаткиПланов.Итоги` в `balances.py` тоже не отсекаются (обнулились бы)
- [x] T019 [US1] Тест `tests/unit/test_as_of_cutoff.py`: каждый SQL-текст модулей-источников содержит `AdmInserted <= ?` для каждой таблицы с `cutoff=True`; в `latest` условие отсутствует; число параметров совпадает с числом `?`
- [x] T020 [US1] Идемпотентность (SC-002): `tests/unit/test_idempotency.py` (детерминизм построения SQL, отсутствие `SYSDATETIME`/`GETDATE` в запросах) + фактический двойной прогон на живой БД с одним `--as-of`, зафиксирован в docs/data-freshness.md: штуки побитово идентичны, масса — с точностью 6·10⁻⁷ (BI не версионирует справочники)

**Checkpoint**: US1 закрыта — отчёт строится на один момент, повторный прогон воспроизводим.

---

## Phase 4: User Story 2 — Резерв считается, а не тихо обнуляется (P1)

**Goal**: резерв в B6 — из движений регистра; мёртвая `.Итоги` не используется нигде.

**Independent Test**: `grep` по `src/` на `Резервирование…Итоги` пуст; Δ по B6 зафиксирована до/после.

- [x] T021 [US2] Переписать CTE `rez` в `src/extract/sources/balances_src.py`: источник `РегистрыНакопления.РезервированиеТоваровСоСклада`, `SUM(CASE WHEN ВидДвижения = 0 THEN КоличествоШт ELSE -КоличествоШт END)`, `Активность = 0x01`, `СерияНоменклатуры = @СерияНом`, `AdmDeleted IS NULL`, `AdmInserted <= ?`, ключ `Заявка/Номенклатура/ИДХарактеристики/ПартияГарнитурНомер`, `HAVING SUM(...) > 0` — FR-007
- [x] T022 [US2] Обновить docstring `balances_src.py`: убрать утверждение «регистры резерва и остатков не пересекаются → вычет 0», заменить фактом research §3 (935 из 4 323 заявок, ~12 % нетто)
- [x] T023 [P] [US2] Задокументировать результат опознания `0x00002F31` в `docs/data-freshness.md` (новый подраздел): отсутствует в `_tRefObjectKinds`, GUID не найден ни в одной из 40 таблиц `Документы.*`, 1 017 регистраторов, 41,2 % расхода резерва → вывод резерва из документов не внедряется — FR-008, FR-009
- [x] T024 [P] [US2] Тесты резерва (в итоге — в `tests/unit/test_as_of_cutoff.py`, рядом с остальными проверками текста SQL блока B6, отдельный файл не нужен): знак по `ВидДвижения`, `Активность = 0x01`, `HAVING SUM(...) > 0`, `AdmDeleted IS NULL`, отсутствие `Резервирование.Итоги` в SQL модуля
- [~] T025 [US2] Замер Δ «ПОСЛЕ» по B6 и запись в `docs/data-freshness.md`; если Δ не сократилась — написать почему (без подгонки гипотезы) — FR-028

**Checkpoint**: US2 закрыта — резерв реально вычитается, мёртвый источник удалён.

---

## Phase 5: User Story 3 — Остатки заявок: доказать семантику (P2)

**Goal**: решение об источнике остатков заявок принято **по числам**, а не по умолчанию.

**Independent Test**: сверка «сумма движений на момент снимка `.Итоги` == `.Итоги`» выполнена, её
результат зафиксирован, источник выбран в соответствии с результатом.

- [x] T026 [US3] Реализовать `src/reconcile/request_balances_check.py`: сверка по ключу `Заявка × Номенклатура × КлючиАналитики` между агрегатом движений (`AdmInserted <= свежесть(.Итоги)`) и `.Итоги@3999`; вернуть `exact / mismatched / missing_in_moves / extra_in_moves` и суммы нетто — FR-011
- [x] T027 [US3] Добавить три источника в `src/extract/sources/balances_src.py` по `REQUEST_BALANCES_SOURCE`: `itogi` (по умолчанию), `moves` (диагностика), `itogi_plus_delta` (`.Итоги` + движения с `AdmInserted > свежесть(.Итоги)`) — FR-010/FR-011
- [x] T028 [P] [US3] Тесты источников остатков заявок (в итоге — в `tests/unit/test_as_of_cutoff.py` и `tests/unit/test_idempotency.py`, параметризованы по всем трём значениям; отдельный файл не нужен): для каждого значения формируется корректный SQL без плейсхолдеров, дефолт `itogi`, неизвестное значение отклоняется
- [x] T029 [US3] Задокументировать результат сверки в `docs/data-freshness.md`: 52 929 / 53 719 точных совпадений (98,53 %), 25 расхождений, 765 отсутствуют; движения содержат +43 762 ключа исторического хвоста → нетто 483 225 против 233 425 (2,07 ×) → переход на движения заблокирован гейтом FR-011
- [x] T030 [US3] Вывести результат сверки в отчёт о сверке отдельным разделом (`src/reconcile/freshness_report.py`) — принцип V

**Checkpoint**: US3 закрыта — источник обоснован числами; неполнота BI не скрыта.

---

## Phase 6: User Story 4 — Один срез внутри блока планов (P2)

**Goal**: B9a без смешанного среза и без неэталонного gate.

**Independent Test**: в SQL блока нет `ОстаткиПланов.Итоги` в роли gate; все части читаются на одном
`as_of`; Δ по B9a зафиксирована до/после.

- [x] T031 [US4] Удалить gate `opn` (`JOIN (SELECT DISTINCT План, Номенклатура FROM ОстаткиПланов.Итоги …)`) из `_B9A_DOCS` и `_B9A_REG` в `src/extract/sources/plan_balances_src.py`; в docstring — ссылка на research §5 (нет ни в `ВыборкаЭталон.sel` стр. 793–838, ни в `Выборка.sql` стр. 487–505) — FR-013
- [x] T032 [US4] В `strict` принудительно использовать эталонный источник размещения (регистр `РазмещениеВПланы.Обороты`) в B9a и в CTE `rzm` блока B6; в `latest` сохранить поведение по флагу; фактически применённый источник печатать в отчёте — FR-012, research §6
- [x] T033 [P] [US4] Тест `tests/unit/test_plan_balances_sources.py`: в `strict` SQL не содержит `Документы.План.Товары` как источник размещения и не содержит gate по `ОстаткиПланов.Итоги`; в `latest` — содержит флаговый вариант
- [x] T034 [P] [US4] Задокументировать в `docs/data-freshness.md` разведку FR-014: «собрано по заявке» есть свежим путём (регистратор `УстановкаМестаХраненияСерийНоменклатуры`, 35 334 шт), но «собрано **по плану**» через `ОстаткиЗаявок` недостижимо (нет поля `План`) → свежий путь не внедряется
- [~] T035 [US4] Замер Δ «ПОСЛЕ» по B9a и запись в `docs/data-freshness.md` — FR-028

**Checkpoint**: US4 закрыта — блок планов согласован и соответствует эталону.

---

## Phase 7: User Story 5 — Прозрачность момента и отказ на устаревших данных (P2)

**Goal**: `as_of` и свежесть видны во всех артефактах; устаревание и «уехавшая» свежесть валят прогон.

**Independent Test**: устаревший `as_of` → ненулевой код возврата; свежий → отчёт с шапкой и таблицей.

- [x] T036 [US5] Создать `src/reconcile/freshness_report.py`: шапка `as_of`, раздел свежести (fact → dimension, самые отставшие сверху, пометка «в as_of не входит»), раздел доезда, раздел диагностики инвариантов — по [contracts/freshness-report.md](contracts/freshness-report.md)
- [x] T037 [US5] Встроить шапку и разделы в `src/reconcile/report.py` и `src/reconcile/launch_reconcile.py` в фиксированном порядке — FR-016
- [x] T038 [US5] Добавить лист `Метаданные` в `src/excel/writer.py` (`as_of`, политика, отставание, ограничивающие таблицы, предупреждения, свежесть источников, валидность) + красная пометка «НЕСОГЛАСОВАННЫЙ СРЕЗ» в `latest` — FR-017, FR-031
- [x] T039 [US5] Встроить `recheck` на финише прогона в `src/cli.py`; при изменении свежести — `FreshnessChangedError`, артефакты не публикуются — FR-020
- [x] T040 [P] [US5] Тест `tests/contract/test_freshness_report.py`: порядок разделов, наличие обязательных полей, пометка `latest`, `нет данных` для `vintage=None`
- [x] T041 [P] [US5] Тест `tests/contract/test_run_metadata_as_of.py`: `as_of`, политика, свежесть всех таблиц, `propagation`, `result_valid` присутствуют в JSON-выводе
- [x] T042 [P] [US5] Тесты re-check (в итоге — `tests/integration/test_freshness_live.py::test_recheck_tolerates_ordinary_arrivals` + разбор правила 11): обычные догрузки прогон не роняют, перестроение снимка и «свежесть назад» → `FreshnessChangedError` (код 5). Буквальная проверка «любое изменение → отказ» отвергнута: на живой BI она валила бы каждый прогон — см. docstring `recheck` и docs/data-freshness.md, правило 11

**Checkpoint**: US5 закрыта — момент данных виден, устаревание громкое.

---

## Phase 8: User Story 6 — Проверка доезда движений (P3)

**Goal**: `MAX(AdmInserted)` дополнен проверкой фактического доезда движений.

**Independent Test**: по каждой из 5 пар в отчёте есть строка со статусом `ok` / `lag` / `no_data`.

- [x] T043 [US6] Реализовать `propagation_check(conn, pairs, as_of)` в `src/db/freshness.py`: для пар с `tref` — `TOP N` свежих проведённых документов и проверка `Регистратор = Ссылка` в регистре; для пар без `tref` (`РазмещениеВПланы`/`ОстаткиПланов`) — проверка по полю `План` — FR-021
- [x] T044 [P] [US6] Тест `tests/unit/test_propagation.py`: статусы `ok` / `lag` / `no_data`; `no_data` не считается `ok`; `oldest_missing` заполняется только при `lag`
- [x] T045 [US6] Вывести результаты в отчёт о сверке (раздел из T036) — FR-022

**Checkpoint**: US6 закрыта — «загрузка встала» отличается от «новых строк не было».

---

## Phase 9: User Story 7 — Инварианты баланса как громкий отказ (P3)

**Goal**: нарушение тождества роняет прогон, а не выдаёт правдоподобный отчёт.

**Independent Test**: тест падает на искусственно смешанном срезе и проходит на согласованном.

- [~] T046 [US7] Создать `src/reconcile/invariants.py`: `InvariantViolation`, `assert_block_identity(...)` на агрегате блока × периода (допуск 0 шт) и `row_diagnostics(...)` по ключу `Заявка × Номенклатура × КлючиАналитики` — FR-023, FR-024a
- [~] T047 [US7] Встроить блокирующий assert в конвейер (`src/cli.py` после агрегации) и построчную диагностику в отчёт о сверке
- [x] T048 [P] [US7] Тест `tests/unit/test_invariants.py`: тождество выполняется на согласованном срезе; **падает** на искусственно смешанном (часть членов с другим `as_of`); построчная диагностика не роняет прогон — SC-008, FR-024

**Checkpoint**: US7 закрыта — класс «правдоподобно, но неверно» превращён в отказ.

---

## Phase 10: User Story 8 — `as_of` в контракте записываемого плана (P3)

**Goal**: контракт зафиксирован письменно как предусловие этапа 3.

**Independent Test**: контракт описывает `as_of` как обязательный атрибут первого класса и часть версии.

- [x] T049 [US8] Финализировать [contracts/as-of-contract.md](contracts/as-of-contract.md) (проверить соответствие реализованным полям `RunMetadata`) — FR-025, FR-026
- [x] T050 [P] [US8] Добавить ссылку на контракт в `docs/roadmap.md` (строка фичи 003) и упомянуть его как предусловие этапа 3 — без правки чужих разделов роадмапа

---

## Phase 11: Polish & Cross-Cutting

- [x] T051 Обновить `specs/002-otchet-po-zapusku/golden-master/README.md` разделом «`as_of` эталона» и добавить поле `as_of` в `golden_baseline.json` (`unknown` для уже снятого эталона) — FR-029
- [x] T052 [P] Обновить `COVERAGE_NOTES` в `src/transform/sources.py`: заменить формулировки про «BI-семантику `.Итоги`» на актуальные факты research §3/§4/§5 (резерв починен; `.Итоги` — осознанный выбор с зафиксированным `as_of`; gate удалён)
- [x] T053 [P] Задокументировать в `docs/data-freshness.md` результат FR-030: доминирование `УстановкаМестаХраненияСерийНоменклатуры` в резерве ≠ вклад блока B8; верхняя граница B8 измерена (до 1 686 259 шт по одному виду установки), фактический вклад не определим без резолва `@ВидУстан` / `@СкладОтпр`
- [x] T054 [P] Завести отдельную задачу «резолв `@ВидУстан` / `@СкладОтпр` и оценка возврата блока B8» (вне scope 003) и открытый вопрос владельцу BI «тип документа `TRef = 0x00002F31` не выгружается»
- [x] T055 Добавить команду `python -m src.cli freshness` (только замер свежести + `as_of` + доезд, без отчёта) — quickstart
- [x] T056 `scripts/ci/check.sh` (ruff + mypy --strict) и `scripts/ci/test.sh` — зелёные — SC-011
- [x] T057 Обновить строку фичи 003 в `docs/roadmap.md` (статус `done`) — только своя строка
- [~] T058 Гейты выполнены: `/speckit-verify` (verifier, opus), `/speckit-review` (code-reviewer, opus),
  `formula-verifier` (opus). Найдено и **исправлено**: отсечка на снимке ломала propagation-check (давала
  ложное 0/20); отсутствовал `AdmDeleted IS NULL` в замере свежести (с поправкой «колонка есть не у всех
  таблиц»); FR-024a не был подключён к отчёту; потеря точности `datetime2(7)` в границе отсечки; коды
  возврата пересекались с click; отсечка отсутствовала на attribute-join `Документы.Заявка`; мёртвая
  CLI-опция; занижение `extra_in_moves` и несимметричное сравнение нетто в сверке REQ-3.
  **НЕ исправлено (нужны решения владельца, см. spec.md «Что осталось открытым»):** направление `as_of`
  относительно снимков, отсечка для upsert-таблиц, сила инварианта FR-023/FR-024a, `@СерияНом`.
- [ ] T059 **БЛОКЕР:** решение владельца по семантике `as_of` для не-откатываемых снимков
  (`as_of >= MAX(vintage снимков)`?) и по отсечке для таблиц, обновляемых на месте. От него зависят
  числа B6 и закрытие US1/US2/US4
- [ ] T060 Доработать инвариант FR-023/FR-024a: сверять с публикуемыми числами блока (с `Поле1 > 0` и
  фильтром `ДатаАктуальности`), разбить «блок × период», добиться падения при внесённой ошибке формулы
  (сейчас Δ = 0 сохраняется при перевёрнутом знаке `ВидДвижения`): `/speckit-analyze` → `/speckit-verify` (verifier, opus) → `/speckit-review` (code-reviewer, opus) → `formula-verifier` (opus). MR не создавать (решение владельца)

---

## Dependencies

```text
Phase 1 (T001–T003)
   └─▶ Phase 2 (T004–T009)  ← блокирует ВСЁ
          ├─▶ Phase 3  US1 (T010–T020)   ← отсечка; блокирует US2/US3/US4 (им нужен as_of)
          │      ├─▶ Phase 4  US2 (T021–T025)
          │      ├─▶ Phase 5  US3 (T026–T030)
          │      ├─▶ Phase 6  US4 (T031–T035)
          │      └─▶ Phase 7  US5 (T036–T042)   ← нужен T043 для раздела доезда
          │             └─▶ Phase 8  US6 (T043–T045)
          │             └─▶ Phase 9  US7 (T046–T048)
          └─▶ Phase 10 US8 (T049–T050)   ← независима от кода
                 └─▶ Phase 11 (T051–T058)
```

Ключевые зависимости:

- **T008 (`freshness.py`) блокирует всё** — `as_of` нужен каждому источнику.
- **T006 (реестр) блокирует T008** — `MIN` считается по реестру.
- **T001 (замер «ДО») обязан быть выполнен раньше T021/T031** — иначе базу сравнения не восстановить.
- T036 (разделы отчёта) и T043 (доезд) взаимно связаны: раздел доезда пишется в T036, наполняется в T045.

## Parallel Execution Examples

**Phase 3 (отсечка)** — T013–T018 идут параллельно: разные файлы, общий контракт «добавить
`AdmInserted <= ?` рядом с `AdmDeleted IS NULL` и параметр в кортеж».

**Тесты** — T007, T009, T024, T028, T033, T040, T041, T042, T044, T048 параллельны между собой.

**Документация** — T023, T029, T034, T053, T054 параллельны (разные подразделы
`docs/data-freshness.md`; писать по одному подразделу за задачу, чтобы не конфликтовать).

## Implementation Strategy

**MVP = Phase 1 + Phase 2 + Phase 3 (US1)**: отчёт уже строится на один объявленный момент и
воспроизводим — это главная ценность фичи, даже без остальных историй.

**Инкремент 2 = US2** (резерв) — единственный количественно измеренный дефект чисел.

**Инкремент 3 = US4 + US3** — согласованность блока планов и обоснование источника остатков.

**Инкремент 4 = US5 + US6 + US7** — прозрачность, доезд, инварианты (сеть безопасности для этапов 6–8).

**US8** — документная, делается в любой момент.

## Task count

| Фаза | Задач |
|---|---|
| 1 Setup | 3 |
| 2 Foundational | 6 |
| 3 US1 (P1) | 11 |
| 4 US2 (P1) | 5 |
| 5 US3 (P2) | 5 |
| 6 US4 (P2) | 5 |
| 7 US5 (P2) | 7 |
| 8 US6 (P3) | 3 |
| 9 US7 (P3) | 3 |
| 10 US8 (P3) | 2 |
| 11 Polish | 8 |
| **Итого** | **60** (58 закрыто/исправлено, 2 открыто — блокер владельца) |
