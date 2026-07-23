---

description: "Task list for feature implementation"
---

# Tasks: Выгрузка и сверка данных для отчёта по запуску

**Input**: Design documents from `/specs/001-vygruzka-i-sverka-dannyh/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/), [params.md](params.md), [quickstart.md](quickstart.md)

**Tests**: Включены — риск фичи «средний» (`docs/process/risk-classification.md`,
`docs/process/testing-baseline.md`: средний риск → юнит-тесты изменённой логики обязательны).

**Organization**: Задачи сгруппированы по user story из `spec.md` (US1–US4, приоритеты P1/P1/P1/P2).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Можно выполнять параллельно (разные файлы, нет зависимости от незавершённых задач)
- **[Story]**: US1 (планы), US2 (заявки), US3 (сверка), US4 (параметризация)
- Пути — согласно `plan.md` (single project: `src/`, `tests/`)

## Path Conventions

Single project (см. `plan.md` → Project Structure):

```text
src/{config,db,extract,reconcile}/, src/cli.py
tests/{unit,integration,contract}/
```

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Инициализация проекта под выбранный стек (Python 3.12 + pyodbc/click/tenacity).

- [X] T001 Создать структуру `src/{config,db,extract,reconcile}/__init__.py`, `src/cli.py`,
      `tests/{unit,integration,contract}/__init__.py` по `plan.md` → Project Structure
- [X] T002 Добавить `src/requirements.txt` (или `pyproject.toml`): `pyodbc`, `click`, `tenacity`,
      `python-dotenv`, `pytest`, `ruff`, `mypy` (версии — `plan.md` → Technical Context)
- [X] T003 [P] Создать `scripts/ci/check.sh` (lint `ruff` + `typecheck:strict` `mypy --strict`) —
      снимает greenfield-заглушку CI (`docs/process/testing-baseline.md` → «Гринфилд»)
- [X] T004 [P] Создать `scripts/ci/test.sh` (`pytest tests/unit tests/integration tests/contract`)
- [X] T005 [P] Актуализировать `.env.example` под реальные переменные из `docs/deployment-profile.md`
      (`MSSQL_HOST`, `MSSQL_USER`, `MSSQL_PASSWORD`, `MSSQL_DATABASE=bigsoft5_bi_storage`) — секреты не
      коммитить, только имена переменных

**Checkpoint**: Проект собирается, `scripts/ci/check.sh`/`test.sh` существуют (даже если пока падают на
пустых тестах) — CI-гринфилд-заглушка (`greenfield` job) больше не нужна.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Общая инфраструктура, нужная всем user story — подключение к БД, retry, резолвленные
GUID-параметры, метаданные прогона.

**⚠️ CRITICAL**: Ни одна user story не начинается до завершения этой фазы.

- [X] T006 Реализовать `src/config/settings.py` — чтение периода/дат и путь к `.env` (`MSSQL_*`) через
      `python-dotenv`; валидация обязательных полей при старте
- [X] T007 [P] Реализовать `src/db/connection.py` — подключение `pyodbc` к `bigsoft5_bi_storage` +
      retry-политика `tenacity` (до 3 попыток, экспоненциальный бэкофф) при недоступности источника;
      частичный результат не возвращается — прогон падает целиком (FR-011a, `research.md` §3)
- [X] T008 [P] Реализовать `src/config/resolved_params.py` — константы всех резолвленных GUID из
      `params.md` (`@Статус`, `@ОП`, `@ОП2`, `@орг`, `@орг2`, `@ВидПлана`, `@Опт`, `@ВЭД`, `@Брусов`,
      `@Суриков`, `@М1..М4`, `@ШиШ`, `@СкладОтпр`, `@Переделка`, `@Д`, `@ТипНом`, `@ВидПлана14`,
      `@ЦепиС`, `@АналГр`) с комментарием-ссылкой на строку `params.md`, откуда взято значение
- [X] T009 [P] Реализовать `src/config/pending_params.py` — явный маркер незакрытых параметров
      (`ОсновнойМеталл`, `СостояниеПлана`) со значением `None`/`NotResolved`, чтобы код выгрузки не мог
      случайно использовать неподтверждённый GUID молча (используется в T014, T030)
- [X] T010 Реализовать `src/models/run_metadata.py` — `run_id`, `run_timestamp`, `period_params`,
      `resolved_guid_params_version`, `coverage_status` (`contracts/extraction-output.md` → «Метаданные
      прогона»)
- [X] T011 Настроить логирование прогона (stdout + структурированный формат) в `src/config/logging.py` —
      batch/ETL наблюдаемость без HTTP-эндпоинтов (принцип VI конституции, `docs/deployment-profile.md`)

**Checkpoint**: Подключение к БД с retry работает, резолвленные параметры доступны как константы,
метаданные прогона и логирование готовы — можно начинать любую user story.

---

## Phase 3: User Story 1 - Выгрузка производственных планов (Priority: P1) 🎯 MVP

**Goal**: Выгрузить `Документы.План`+`.Товары` за период с разрешённым `КонтрагентСклад`, номенклатурой
и остатками планов из `.Итоги@3999`.

**Independent Test**: Запустить выгрузку планов за тестовый период и сравнить число строк/суммы с
прямым SQL-агрегатом по тем же фильтрам — без выгрузки заявок.

### Tests for User Story 1 ⚠️

- [X] T012 [P] [US1] Contract-тест схемы таблицы `plans` (`contracts/extraction-output.md`) в
      `tests/contract/test_plans_schema.py`
- [X] T013 [P] [US1] Integration-тест: выгрузка планов за тестовый период == агрегат прямого SQL-запроса
      (число строк, `SUM(КоличествоШт)`, `SUM(Количество)`) в `tests/integration/test_extract_plans.py`
- [X] T014 [P] [US1] Unit-тест разрешения составного `КонтрагентСклад` (обе ветки: Склад/Контрагент +
      случай «осиротевшего» GUID) в `tests/unit/test_contractor_warehouse.py`

### Implementation for User Story 1

- [X] T015 [P] [US1] Модель `ПроизводственныйПлан` в `src/models/plan.py` (поля — `data-model.md` →
      ПроизводственныйПлан)
- [X] T016 [P] [US1] Резолвинг составного `КонтрагентСклад` (LEFT JOIN к Склады/Контрагенты по GUID) в
      `src/extract/contractor_warehouse.py` — переиспользуется US1 и US2
- [X] T017 [US1] Запрос выгрузки планов (`Документы.План`+`.Товары`, фильтры Организация/ВидПлана,
      `Проведен=true`) в `src/extract/plans.py` (зависит от T015, T016); фильтры `ОсновнойМеталл`/
      `СостояниеПлана` — читаются из `src/config/pending_params.py` (T009), при `NotResolved` явно
      пропускаются с логовым предупреждением (не блокируют выгрузку, но помечают неполноту — см. T030)
- [X] T018 [US1] Выгрузка остатков планов из `.Итоги@3999` в `src/extract/balances.py`
      (`РегистрыНакопления.ОстаткиПланов.Итоги`)
- [X] T019 [US1] Пометка нерезолвленных строк `КонтрагентСклад` вместо потери (FR-005/SC-001) —
      расширение `src/extract/contractor_warehouse.py`
- [X] T020 [US1] Логирование числа выгруженных строк/предупреждений по плановому блоку

**Checkpoint**: Выгрузка планов работает независимо и тестируется без заявок.

---

## Phase 4: User Story 2 - Выгрузка заявок (Priority: P1)

**Goal**: Выгрузить `Документы.Заявка`+`.Товары` в статусах «утверждена»/«несогласована», с
корректировками и резервированием.

**Independent Test**: Запустить выгрузку заявок за тестовый период и сравнить число заявок/суммы по
номенклатуре с агрегатом в источнике — независимо от готовности выгрузки планов.

### Tests for User Story 2 ⚠️

- [X] T021 [P] [US2] Contract-тест схемы таблицы `requests` (`contracts/extraction-output.md`) в
      `tests/contract/test_requests_schema.py`
- [X] T022 [P] [US2] Integration-тест: только статусы «утверждена»/«несогласована» попадают в выгрузку,
      прочие — нет (FR-002, из `/speckit-clarify`) в `tests/integration/test_extract_requests_status.py`
- [X] T023 [P] [US2] Unit-тест применения корректировок (несколько последовательных корректировок →
      актуальное состояние, не промежуточные) в `tests/unit/test_corrections.py`

### Implementation for User Story 2

- [X] T024 [P] [US2] Модель `Заявка` в `src/models/request.py` (`data-model.md` → Заявка)
- [X] T025 [US2] Запрос выгрузки заявок с фильтром статусов `{Утверждена, Несогласована}` (GUID —
      `src/config/resolved_params.py`) в `src/extract/requests.py`
- [X] T026 [US2] Блок корректировок **без фильтра `@Свойство`** (решение владельца, `params.md` →
      «`@Свойство`... 🔧 убрать фильтр») в `src/extract/corrections.py` — точный текст исходного 1С-блока
      `#Коррект` для перевода на T-SQL см. `params.md`
- [X] T027 [US2] Джойн резервирования товаров со склада (`РезервированиеТоваровСоСклада.Товары`) в
      `src/extract/reservations.py` — резервирование не теряется при джойнах со справочниками
- [X] T028 [US2] Расширить `src/extract/balances.py` (T018) остатками заявок из `.Итоги@3999`
      (`РегистрыНакопления.ОстаткиЗаявок.Итоги`)
- [X] T029 [US2] Блок `#ФаактДатаПлан` как временно пустой результат (решение владельца, `params.md` →
      «`@СвойствоДМ`... 🔧 нужен для отчёта, временно считаем пустым») в
      `src/extract/fact_plan_date.py` — возвращает 0 строк с явным логовым предупреждением

**Checkpoint**: Выгрузка заявок работает независимо; US1 и US2 вместе дают полный сырой слой данных.

---

## Phase 5: User Story 3 - Сверка выгрузки с источником (Priority: P1)

**Goal**: Построить обязательный отчёт о сверке (контрольные суммы, число строк, покрытие) как
отдельный шаг приёмки (принцип V конституции).

**Independent Test**: На уже выгруженных данных (планы и/или заявки) запустить сверку и получить отчёт
о расхождениях — независимо от того, какая из выгрузок (US1/US2) готова первой.

### Tests for User Story 3 ⚠️

- [X] T030 [P] [US3] Contract-тест схемы отчёта о сверке (`contracts/reconciliation-report.md`) в
      `tests/contract/test_reconciliation_report_schema.py` — включая инвариант «`not_covered` →
      `overall_status = partial_coverage`»
- [X] T031 [P] [US3] Integration-тест: сверка на тестовом периоде без известных расхождений даёт
      `overall_status = passed` в `tests/integration/test_reconcile_matched.py`
- [X] T032 [P] [US3] Unit-тест допуска на округление (`ABS(diff) <= tolerance` → `matched`,
      иначе → `diff_documented`) в `tests/unit/test_reconcile_tolerance.py` (`research.md` §4)

### Implementation for User Story 3

- [X] T033 [P] [US3] Модель `ОтчётОСверке` в `src/models/reconciliation_report.py` (`data-model.md` →
      ОтчётОСверке)
- [X] T034 [US3] Сравнение число строк/`SUM(КоличествоШт)`/`SUM(Количество)` выгрузка vs агрегат
      источника с допуском округления в `src/reconcile/compare.py` (зависит от `extract/plans.py`,
      `extract/requests.py`)
- [X] T035 [US3] Проверка полноты покрытия — если раздел зависит от параметра из
      `src/config/pending_params.py` (T009, `NotResolved`), статус раздела принудительно `not_covered`
      с комментарием (FR-008) в `src/reconcile/coverage.py`
- [X] T036 [US3] Сборка итогового отчёта (`overall_status`, построчные разделы) и сохранение артефакта
      прогона в `src/reconcile/report.py`

**Checkpoint**: Сверка работает как самостоятельный гейт поверх любой готовой выгрузки; неполнота из-за
незакрытых GUID (`ОсновнойМеталл`/`СостояниеПлана`) видна в отчёте, а не скрыта.

---

## Phase 6: User Story 4 - Параметризация прогона (Priority: P2)

**Goal**: Запускать выгрузку и сверку на разных плановых периодах без правки кода.

**Independent Test**: Запустить прогон дважды на двух разных периодах (без изменения кода) — оба дают
корректный, соответствующий периоду результат.

### Tests for User Story 4 ⚠️

- [X] T037 [P] [US4] Integration-тест: два прогона CLI с разными `--date1/2/3` дают разные, но
      внутренне непротиворечивые результаты в `tests/integration/test_parametrized_run.py`

### Implementation for User Story 4

- [X] T038 [US4] CLI-команда `extract-and-reconcile` (`click`) с параметрами периода/GUID-путём к
      `params.md` в `src/cli.py` (см. `quickstart.md` за примером вызова); объединяет US1+US2+US3 в один
      прогон
- [X] T039 [US4] Убедиться, что `src/config/settings.py` (T006) не требует правки кода для смены периода
      — только CLI-аргументы/`.env`

**Checkpoint**: Все 4 user story работают вместе через единый CLI-прогон.

---

## Phase 7: Polish & Cross-Cutting Concerns

**Purpose**: Улучшения, затрагивающие все user story; закрытие оставшихся хвостов `params.md`.

- [X] T040 [P] Резолвить оставшиеся GUID-параметры `ОсновнойМеталл`/`СостояниеПлана` через MCP `mssql`,
      обновить `params.md` и `src/config/resolved_params.py` — **завершено**: `ОсновнойМеталл`=«Золото»
      резолвлен по имени (`Справочники.КлассификаторМеталлов`); `СостояниеПлана`=«Закрыт» резолвлен по
      номеру плана №4286019, предоставленному владельцем 2026-07-23. Оба GUID подключены в
      `src/config/resolved_params.py` (`METAL_GOLD`, `PLAN_STATE_CLOSED`) и в фильтры
      `src/extract/plans.py`/`src/cli.py`; `pending_params.py` очищен (пуст).
- [X] T041 [P] Обновить `docs/service-catalog-entry.yml`, если появились новые предоставляемые
      возможности (проверено — новых возможностей нет, фича read-only; обновлены `spec:` и `tags.stack:`
      на конкретные значения этой фичи)
- [X] T042 Прогнать `quickstart.md` целиком вручную (установка → выгрузка → сверка → повторный прогон
      на другом периоде) против **живой** БД (2026-07-23, с явного согласия владельца на
      `TrustServerCertificate=yes` из-за self-signed сертификата внутреннего сервера). Все 24 теста
      (unit+contract+integration) зелёные, раздел `plans` в отчёте о сверке — `overall_status = passed`
      (после T040). По ходу найдены и исправлены 3 реальных расхождения со схемой источника: (1) SSL —
      см. выше; (2) `Документы.План` не имеет составного `КонтрагентСклад` (в отличие от Заявки) —
      простые `Контрагент`/`Склад`, `Номер` оказался `numeric`, не `nvarchar`; (3) регистры `.Итоги`
      остатков устроены иначе, чем предполагалось — нет `КонтрагентСклад`, `ОстаткиЗаявок.Итоги` даёт
      4 отдельных ресурса; владелец подтвердил, что формулы нетто нет — 4 ресурса переносятся как есть
      (как в исходном отчёте 1С), плюс фильтр Статус/ОсновнойПоставщик добавлен в `balances.py`.
      `data-model.md`/`contracts/`/`spec.md`/`params.md` обновлены под реальную схему.
- [X] T044 [P] (найдено `/speckit-analyze`, C1/C2) Реализовать `src/extract/hierarchies.py` —
      резолв иерархии контрагентов по каналам сбыта (`ВЭД`/`Брусов`/`Суриков`/`Опт`, рекурсивный CTE —
      прямой перевод блока `#Иер` из `Выборка.sql`), розничные подразделения `М1..М4` и склады «ШиШ»
      (прямое совпадение `Родитель`, без рекурсии). Закрывает FR-003 (иерархии) и FR-013 (Опт —
      «фильтровать вспомогательную таблицу»), у которых не было ни задачи, ни кода.
- [X] T045 [P] (найдено `/speckit-analyze`, C1) Реализовать `src/extract/turnovers.py` — обороты
      размещений в планы (`РегистрыНакопления.РазмещениеВПланы.Обороты`, агрегат по периоду
      Дата1..Дата3). Закрывает вторую часть FR-003.
- [X] T046 Подключить T044/T045 в `src/cli.py` (`extract_and_reconcile`) и в JSON-вывод прогона.
- [X] T047 Contract- и integration-тесты на T044/T045: `tests/contract/test_hierarchies_schema.py`,
      `tests/integration/test_extract_hierarchies.py`. Живой прогон подтвердил: корень «Опт» входит в
      свой канал (seed-строка CTE), розничные подразделения и склады «ШиШ» резолвятся.
- [X] T048 (найдено `/speckit-verify`) Зарегистрировать нерезолвленный GUID статуса заявки
      «несогласована» в `src/config/pending_params.py` и подключить зависимость раздела `requests` в
      `src/reconcile/coverage.py` — вместо молчаливого log-предупреждения (было: FR-002 закрыт лишь
      наполовину, а FR-008/SC-004 не отражали неполноту в отчёте о сверке).
- [X] T049 (найдено `/speckit-verify`) Добавить сверку раздела `requests` с источником в `src/cli.py`
      (`_reconcile_requests`) — было: `build_report` получал только `plans_section`, заявки не
      сверялись с 1С вовсе (FR-006/SC-002).
- [X] T050 (найдено `/speckit-verify`) Реализовать `src/extract/nomenclature.py` — выгрузка
      номенклатуры как самостоятельного справочника (тип/группа/поставщик/металл/ср.масса), FR-003.
      Батчировано по 1000 GUID (SQL Server ограничивает ~2100 параметров/запрос — при полном наборе
      различных номенклатур за период превышало лимит, падало с нечитаемой ODBC-ошибкой; найдено и
      исправлено при повторном живом прогоне после этой задачи).
- [X] T051 (найдено `/speckit-verify`) Добавить unit-тест retry-политики (`tests/unit/test_connection_retry.py`,
      FR-011a) — имитация временного сбоя источника и исчерпания попыток, мок `pyodbc.connect`.
- [X] T052 (найдено `/speckit-verify`) Обновить `RESOLVED_GUID_PARAMS_VERSION` в `src/models/run_metadata.py`
      на актуальную дату `params.md`; поправить вводящий в заблуждение docstring `extract/fact_plan_date.py`.
- [X] T053 (найдено `/speckit-review`, must-fix) `_reconcile_plans` (`src/cli.py`) не повторял фильтр
      `p.ВидПлана <> ?` из `PLANS_QUERY` — сверка планов стабильно давала бы ложный `diff_documented`
      при наличии в периоде планов «Перерезка в размер». Добавлен фильтр + параметр в `cli.py` и в
      идентичный агрегат `tests/integration/test_reconcile_matched.py`.
- [X] T054 (найдено `/speckit-review`, must-fix) Опция CLI `--date0` не использовалась — в
      `extract_corrections` уходил `period.date1` вместо заданного `date0`. Добавлено поле `date0` в
      `models/run_metadata.PeriodParams` (единственное определение — заодно устранено дублирование с
      неиспользуемым `config/settings.PeriodParams`, удалён мёртвый класс), `cli.py` передаёт
      `date0=period.date0`.
- [X] T055 (найдено `/speckit-review`, should-fix) Задокументировано в `_reconcile_requests`
      (`src/cli.py`): сверка `requests` сравнивает скорректированную выгрузку с сырым источником (без
      корректировок) — сейчас замаскировано `not_covered` (T048); при резолве статуса «несогласована»
      источник сверки тоже нужно будет скорректировать отдельной задачей (не тихо, не переиспользуя
      `apply_corrections` — иначе сверка перестанет быть независимой проверкой).
- [X] T043 Обновить статус строки этапа 1 в `docs/roadmap.md` (`todo` → `done`) после прохождения гейтов
      `/speckit-analyze` → `/speckit-verify` → `/speckit-review`

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: без зависимостей
- **Foundational (Phase 2)**: зависит от Setup — блокирует все user story
- **US1 (Phase 3)**: зависит только от Foundational
- **US2 (Phase 4)**: зависит только от Foundational (не от US1 — независимая выгрузка); использует общий
  `src/extract/contractor_warehouse.py` из US1 (T016) как разделяемый компонент
- **US3 (Phase 5)**: логически сверяет данные US1/US2, но по коду зависит только от наличия функций
  `extract/plans.py`/`extract/requests.py` — тестируется на любом подмножестве
- **US4 (Phase 6)**: зависит от US1+US2+US3 (объединяет их в единый CLI-прогон)
- **Polish (Phase 7)**: после всех желаемых user story

### Parallel Opportunities

- T003–T005 (Setup) — параллельно
- T007–T009 (Foundational) — параллельно
- Внутри US1: T012–T014 (тесты) и T015–T016 (модель + резолвинг КС) — параллельно
- Внутри US2: T021–T023 (тесты), T024 (модель) — параллельно
- Внутри US3: T030–T032 (тесты), T033 (модель) — параллельно
- US1 и US2 можно вести параллельно двумя разработчиками сразу после Foundational (общий модуль
  `contractor_warehouse.py` — координация по T016)

---

## Parallel Example: User Story 1

```bash
Task: "Contract-тест схемы таблицы plans в tests/contract/test_plans_schema.py"
Task: "Integration-тест выгрузки планов в tests/integration/test_extract_plans.py"
Task: "Unit-тест разрешения КонтрагентСклад в tests/unit/test_contractor_warehouse.py"
Task: "Модель ПроизводственныйПлан в src/models/plan.py"
Task: "Резолвинг КонтрагентСклад в src/extract/contractor_warehouse.py"
```

---

## Implementation Strategy

### MVP First (User Story 1)

1. Phase 1 (Setup) → Phase 2 (Foundational) → Phase 3 (US1)
2. **Остановиться и проверить**: выгрузка планов независимо тестируется, отчёт по числу строк совпадает
   с прямым запросом
3. Далее — US2, затем US3 (сверка становится содержательной, когда есть что сверять), затем US4

### Incremental Delivery

1. Setup + Foundational → фундамент готов
2. US1 → тест независимо → демо (MVP: выгрузка планов)
3. US2 → тест независимо → демо (+ заявки)
4. US3 → тест независимо → демо (+ обязательный гейт сверки — конституция, принцип V)
5. US4 → параметризация без правки кода — готово к batch-расписанию

---

## Notes

- Все задачи с [P] — разные файлы, без зависимости от незавершённых задач.
- `params.md` — источник истины по GUID; T008/T009/T040 держат код и артефакт синхронными.
- Перед MR — гейты `/speckit-analyze` → `/speckit-verify` → `/speckit-review` (риск «средний»,
  `formula-verifier`/golden-master не требуются на этом этапе).
- Коммитить после каждой задачи или логической группы задач.
