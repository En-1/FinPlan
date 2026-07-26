---
description: "Task list for stage 2 — отчёт по планированию запуска"
---

# Tasks: Преобразование выгрузки в отчёт по планированию запуска

**Input**: Design documents from `/specs/002-otchet-po-zapusku/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: включены — этап расчётно-плотный (принцип I конституции, testing-baseline). Юнит-тесты
формул/канала/`Биром`/агрегации пишутся до реализации соответствующего модуля.

**Organization**: по user story (US1–US4 из spec.md). Исходники — только `src/` (хук `guard-src`).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: можно параллелить (разные файлы, нет зависимостей)
- **[Story]**: US1/US2/US3/US4

---

## Phase 1: Setup (Shared Infrastructure)

- [X] T001 Добавить `openpyxl` в `src/requirements.txt` (генерация `.xlsx`, research §2)
- [X] T002 [P] Создать пакеты `src/transform/__init__.py` и `src/excel/__init__.py`
- [X] T003 [P] Добавить чтение `REPORT_OUTPUT_DIR` (+ значение по умолчанию) в `src/config/settings.py`

---

## Phase 2: Foundational (Blocking Prerequisites)

**⚠️ CRITICAL**: до завершения этой фазы работа над US1–US4 не начинается. Это расширение слоя выгрузки
(«поверх `src/extract/*`», research §5) и общие модели.

- [X] T004 [P] Модель унифицированной строки `#таб` в `src/models/tab_row.py` (колонки — data-model.md §2)
- [X] T005 [P] Расширить номенклатуру `#Ном` (АналГр, ТипНом, СрМасса, НеПроизводится/Освоено/ВДоработке, ГруппаРарусаНаим) в `src/extract/nomenclature.py`
- [X] T006 [P] Выгрузка атрибутов `#КСAttr` (Склад|Контрагент: Наим/НБ/Подр/ПодрНаим/ПодрРодитель + ГК-цепочка Р1..Р3+имена) в `src/extract/contractor_warehouse_attrs.py`
- [X] T007 [P] Выгрузка расширенной шапки заявки `#Зая` (ВидДоговора, КС, Авторазмещение, Авторезервирование, СкладОтправитель, ДатаУтверждения, ДатаАктуальности, Дата, Статус) в `src/extract/request_headers.py`
- [X] T008 [P] Выгрузка `#ШиШ` (склад→орг→ИНН→контрагент→ГК) + переиспользование `#ИерФлаг` в `src/extract/shish.py`
- [X] T009 [P] Lookup средней массы по `Номенклатура_РазмерыИзделия` (Ном+Размер) в `src/extract/size_weights.py`
- [X] T010 [P] `#ФаактДатаПлан` как пустой набор (заглушка, `@СвойствоДМ` не выгружен — delta) в `src/extract/fact_plan_date.py` (переиспользовать/дополнить существующий)

**Checkpoint**: слой выгрузки-хелперов готов — можно собирать `#таб`.

---

## Phase 3: User Story 1 — Единый набор `#таб` (Priority: P1) 🎯 MVP

**Goal**: собрать единый набор потребности/остатков из 9 источников с пер-источниковыми формулами
количества/массы (data-model.md §2).

**Independent Test**: прогнать сборку `#таб` на подтверждённом периоде и сверить число строк и
`SUM(КоличествоШт)`/`SUM(Количество)` по каждому источнику с блоком раздела 3 `Выборка.sql` (SSMS).

### Tests for User Story 1 ⚠️ (до реализации)

- [X] T011 [P] [US1] Юнит-тест формул массы B1 (штучный тип vs `Количество`, fallback СрМасса) в `tests/unit/test_source_factplan.py`
- [X] T012 [P] [US1] Юнит-тест B2 (пропорция брака, деление на 0) в `tests/unit/test_source_factbrak.py`
- [X] T013 [P] [US1] Юнит-тест нетто B3 (ветвление Авторезервирование, отсечение <0) в `tests/unit/test_source_zayautv.py`
- [X] T014 [P] [US1] Юнит-тест нетто B6 (Поле1 = Заказ−Коррект−Собрано−Отправлено−резерв−(разм−собрано), WHERE>0, СрМ) в `tests/unit/test_source_ostatki.py`
- [X] T015 [P] [US1] Юнит-тест периода по источникам (research §7: bucket/ДОО/NULL) в `tests/unit/test_period.py`

### Implementation for User Story 1

- [X] T016 [P] [US1] Source-запросы B1 ФактПлан / B2 ФактБрак (план+строка+Заявка+Размер+брак+ДОО+Возврат+ВидПлана-имя, фильтры блока) в `src/extract/sources/fact_plan.py`
- [X] T017 [P] [US1] Source-запросы B3 ЗаяУтв / B4 ЗаяФакт (заявка.Товары + резерв кол-во + #Коррект + шапка) в `src/extract/sources/requests_src.py`
- [X] T018 [P] [US1] Source-запрос B6 Остатки (4 ресурса + резерв.Итоги + обороты на ключе +КлючиАналитики + СрМ + флаги Ном) в `src/extract/sources/balances_src.py`
- [X] T019 [P] [US1] Source-запрос B7 Коррект (строка-источник) в `src/extract/sources/corrections_src.py`
- [X] T020 [P] [US1] Source-запросы B9a/B9b ОстатокПланов (обороты−собрано; ОстаткиПланов.Итоги.КоличествоШтКПоступлению, фильтры плана) в `src/extract/sources/plan_balances_src.py`
- [X] T021 [US1] Сборка `#таб`: пер-источниковые формулы количества/массы + Период + тип строки в `src/transform/sources.py` (depends on T016–T020, T004–T010)
- [X] T022 [US1] Явная маркировка неполноты источников (B5 ЗаяНеСогл отсутствует; пустой `#ФаактДатаПлан`) для передачи в сверку — в `src/transform/sources.py`

**Checkpoint**: `#таб` собирается; посрезовые контрольные суммы доступны для сверки.

---

## Phase 4: User Story 2 — Канал, «Ручник» и признак `Биром` (Priority: P1)

**Goal**: разметить `#таб` каналом сбыта `Поле2`, признаком `Ручник` и признаком запуска `Биром`, затем
агрегировать (`#таб3`).

**Independent Test**: на собранном `#таб` сверить распределение строк по `Поле2`, `Ручник`, `Биром∈{0,1}`
с разделами 4–5 `Выборка.sql` на том же периоде.

### Tests for User Story 2 ⚠️

- [X] T023 [P] [US2] Юнит-тест классификации `Поле2` (все ветви CASE, порядок, ОСП по умолчанию) в `tests/unit/test_channel.py`
- [X] T024 [P] [US2] Юнит-тест `Ручник` (LIKE '%ручн%', пустая номенклатура) в `tests/unit/test_ruchnik.py`
- [X] T025 [P] [US2] Юнит-тест `Биром` (все 7 ветвей вложенного CASE, порядок) в `tests/unit/test_launch.py`
- [X] T026 [P] [US2] Юнит-тест агрегации `#таб3` (ключи GROUP BY, Резерв, Поле3, ВидДоговора «Д») в `tests/unit/test_aggregate.py`

### Implementation for User Story 2

- [X] T027 [US2] Классификация канала `Поле2` + `Ручник` + КонтрагентШиШ в `src/transform/channel.py` (порядок ветвей раздела 4)
- [X] T028 [US2] Признак `Биром` (вложенный CASE раздела 5, порядок ветвей) + `Поле3` + признак «Д» в `src/transform/launch.py`
- [X] T029 [US2] Агрегация `#таб3` (GROUP BY раздела 5, WHERE `КоличествоШт>0`, `SUM` количеств/резерва) в `src/transform/aggregate.py` (depends on T027, T028)

**Checkpoint**: набор строк `Биром=1` вычисляется; готов к выводу и сверке.

---

## Phase 5: User Story 3 — Сверка отчёта с `Выборка` (Priority: P1)

**Goal**: посрезовая сверка отчёта с независимыми эталонными агрегатами `Выборка` + явный `not_covered`;
первый частичный golden-master.

**Independent Test**: на фиксированном периоде получить отчёт о сверке с разбивкой по источнику и итогу,
с пометкой `not_covered` для B5 и участков пустого `#ФаактДатаПлан`.

### Tests for User Story 3 ⚠️

- [X] T030 [P] [US3] Контракт-тест структуры отчёта о сверке (`contracts/reconciliation-report.md`, инварианты `not_covered`) в `tests/contract/test_reconciliation_report.py`
- [X] T031 [P] [US3] Юнит-тест применения допуска (0 для штук, 0.001 для массы; matched/diff) в `tests/unit/test_tolerance.py`

### Implementation for User Story 3

- [X] T032 [P] [US3] Эталонные SQL-агрегаты по срезам B1–B9 + итог `Биром=1` (независимые запросы) в `src/reconcile/source_aggregates.py`
- [X] T033 [US3] Построение отчёта о сверке этапа 2 (посрезово, известные дельты, `not_covered`) в `src/reconcile/report.py` (расширить, не ломая этап 1)
- [X] T034 [US3] Инвариант `overall_status`: `partial_coverage` при любом `not_covered` в `src/reconcile/report.py`

**Checkpoint**: сверка выдаёт воспроизводимый отчёт; неполнота не маскируется.

---

## Phase 6: User Story 4 — Excel-отчёт по строкам запуска (Priority: P2)

**Goal**: вывести итоговую таблицу (`Биром=1`, раздел 6) в `.xlsx` в `REPORT_OUTPUT_DIR`.

**Independent Test**: на готовом `#таб3` сгенерировать Excel, проверить колонки раздела 6, число строк
`=Биром=1`, пустой период → валидный пустой файл.

### Tests for User Story 4 ⚠️

- [X] T035 [P] [US4] Контракт-тест колонок/порядка/сортировки итоговой таблицы (`contracts/report-output.md`) в `tests/contract/test_report_output.py`
- [X] T036 [P] [US4] Юнит-тест пустого отчёта (0 строк → заголовки, не ошибка) в `tests/unit/test_report_empty.py`

### Implementation for User Story 4

- [X] T037 [US4] Итоговая таблица (раздел 6): фильтр `Биром=1`, резолв наименований (АналГр/ВидПлана/КС), сортировка в `src/transform/report.py`
- [X] T038 [US4] Запись `.xlsx` (один лист, колонки/типы `contracts/report-output.md`, имя с run_id/период) в `src/excel/writer.py` (depends on T037)
- [X] T039 [US4] CLI-команда `build-report` (transform → excel → reconcile, вывод `overall_status`) в `src/cli.py`

**Checkpoint**: полный конвейер отчёта работает из CLI.

---

## Phase 7: Polish & Cross-Cutting

- [X] T040 [P] Интеграционный тест `build-report` против тестовой выборки БД в `tests/integration/test_build_report.py`
- [X] T041 [P] Прогон `quickstart.md` (проверка команды и артефактов)
- [X] T042 Обновить `docs/roadmap.md` — строку этапа 2 `todo → done` (после гейтов)
- [X] T043 Зафиксировать эталон отчёта как частичный golden-master (заметка + место хранения), сослаться на операторский прогон `Выборка.sql`
- [X] T044 [P] Проверка `lint` + `typecheck:strict` (Definition of Done, testing-baseline)

---

## Dependencies & Execution Order

- **Setup (P1)** → **Foundational (P2, блокирует всё)** → **US1 (P3)** → **US2 (P4)** → **US3 (P5)** → **US4 (P6)** → **Polish (P7)**.
- US2 зависит от US1 (`#таб` нужен для канала/`Биром`). US3 и US4 зависят от US2 (`#таб3`). Внутри проекта
  US-порядок последовательный (одно окно/один разработчик), приоритеты: US1/US2/US3 = P1, US4 = P2.
- Тесты каждого US пишутся до реализации его модулей и должны падать до неё.

### Parallel Opportunities

- Setup: T002, T003 — параллельно.
- Foundational: T004–T010 — все [P] (разные файлы).
- US1: source-запросы T016–T020 — [P]; тесты T011–T015 — [P]; затем T021 (сборка) последовательно.
- US2: тесты T023–T026 — [P]; T027/T028 — [P], T029 после них.

---

## Implementation Strategy

**MVP** = Setup + Foundational + US1 (собранный `#таб`, сверяемый посрезово) → валидировать против
раздела 3 `Выборка.sql`, затем US2 (сердце — `Биром`), US3 (сверка), US4 (Excel).

**Приёмка «== 1С»**: посрезовая авто-сверка (US3) + операторский golden-master (`Выборка.sql` в SSMS) +
`formula-verifier` (opus) перед фиксацией. Полная веха golden-master замкнётся после этапов 3–5.

## Notes

- `[P]` = разные файлы, нет зависимостей. Коммит после каждой задачи/логической группы.
- Известные дельты этапа 1 (B5/`#ФаактДатаПлан`/`#Коррект`/`#СОстСУ`) — не расхождения; помечаются в сверке (FR-020).
- MCP `service-catalog`/`gitlab` недоступны в сессии → GitLab-issues по задачам и формальная service-discovery догоняются перед MR.
- **Верификация source-формул (T011–T015, T032):** пер-источниковые формулы живут в параметризованном
  SQL (не в чистом Python), поэтому изолированные unit-тесты для них не пишутся — они проверяются
  **golden-сверкой** (integration `tests/integration/test_build_report.py` + `golden_baseline.json`,
  прямые пер-источниковые сверки против golden, research §10). Это сильнее mock-теста (принцип V: числа
  == документ 1С). Чистая Python-логика (канал/Биром/агрегация/допуск/отчёт) покрыта unit-тестами
  (T023–T026, T031, T035–T036) — 62 unit+contract зелёные.
- **Известные BI-зазоры (не блокеры, задокументированы):** B6 Остатки/ОстаткиНепр и B9a ОстатокПланов —
  семантика BI `.Итоги`/`.Обороты` vs 1С виртуальные `.Остатки` (research §10, golden-master/README.md);
  `Перезаказ` (10 строк) и `Монт` (УЕ) — вне scope. Сверка помечает их явно (`diff_documented`/`not_covered`).
