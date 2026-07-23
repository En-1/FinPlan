# Implementation Plan: Выгрузка и сверка данных для отчёта по запуску

**Branch**: `001-vygruzka-i-sverka-dannyh` | **Date**: 2026-07-21 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-vygruzka-i-sverka-dannyh/spec.md`

## Summary

Выгрузить из `bigsoft5_bi_storage` (MSSQL, BI-формат 1С:Рарус — единственный физический источник и для
«1С», и для «mcp-БД» на этом этапе) производственные планы (`Документы.План`+`.Товары`), заявки
(`Документы.Заявка`+`.Товары`, корректировки, резервирование) и сопутствующие справочники/остатки
(`.Итоги@3999`, составной `КонтрагентСклад`), затем провести обязательную сверку с источником
(контрольные суммы, число строк) как отдельный гейт приёмки. Технический подход: Python-CLI поверх
`pyodbc`, параметризация периода/GUID через CLI+env, retry при недоступности источника, отчёт о сверке
как структурированный артефакт (для последующего потребления этапом 2).

## Technical Context

**Language/Version**: Python 3.12

**Primary Dependencies**: `pyodbc` (MSSQL/ODBC Driver 18), `click` (CLI-параметризация), `tenacity`
(retry с бэкоффом — FR-011a), `python-dotenv` (чтение секретов/параметров из `.env`/CI-переменных)

**Storage**: MSSQL `bigsoft5_bi_storage` (единственный источник — read-only на этом этапе; см.
[research.md](research.md) §2)

**Testing**: `pytest` (`tests/unit`, `tests/integration` — против тестовой выборки БД,
`tests/contract` — схема выходных данных/отчёта о сверке); имена команд — по
`docs/process/testing-baseline.md` (`lint`/`typecheck:strict`/`test`)

**Target Platform**: Linux (GitLab CI runner `int_service`, без Container Registry/SSH — см.
`docs/deployment-profile.md`); локальный запуск разработчика — любая ОС с ODBC Driver 18

**Project Type**: CLI/batch-скрипт (single project; не web-service — принцип VI конституции)

**Performance Goals**: Не нормируются жёстко на этом этапе (batch, не interactive); ориентир — прогон
за период планирования (месяц) должен укладываться в разумное окно ночного batch-job (не секунды, но и
не часы); точный SLA — вне скоупа этой фичи (см. `docs/deployment-profile.md`, «периодичность — TODO»).

**Constraints**: read-only к источнику (FR-011); retry (до 3 попыток) при временной недоступности
источника, без частичного результата (FR-011a); сверка с допуском на округление до точности
`numeric`-полей источника, не смысловое искажение (см. `research.md` §4); секреты только из env/CI
(FR-010); `.mcp.json`/`Выборка.sql`/`Выборка.sel` не изменяются.

**Scale/Scope**: Заявки в БД — порядка 2.5M строк за всю историю; за один плановый период (месяц) после
фильтров по статусу/датам/организации — ожидается на 1-2 порядка меньше (десятки-сотни тысяч строк).
Точный объём подтверждается на первом реальном прогоне (`/speckit-implement`).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Принцип | Оценка | Комментарий |
|---|---|---|
| I. Числа == источник | PASS | Каждое расчётное правило выгрузки получит трассу REQ→запрос→проверка в `data-model.md`/`contracts/`; сверка — гейт приёмки (FR-006/007). |
| II. ФинПлан — источник истины оперативного плана | N/A | Запись плана — этап 3, вне скоупа этой фичи (FR-011: read-only). |
| III. Безопасность записи в mcp-БД | N/A | Эта фича не пишет в mcp-БД (только читает). |
| IV. Явный контракт данных и границы владения | PASS | Фича только читает `Выборка.sql`-источники; master-data не создаёт и не пишет. |
| V. Сверка выгрузки с источником | PASS | Ядро фичи — US3/FR-006-008, отдельный обязательный шаг, не подмножество тестов. |
| VI. batch/ETL, не HTTP-сервис | PASS | CLI (`click`), без веб-эндпоинта, без `/healthz`. |
| VII. Конфигурация MCP и секреты | PASS (с оговоркой) | `.mcp.json`/`Выборка.sql`/`.sel` не изменяются; секреты — env/CI. Обнаруженный секрет в `.mcp.json` — известный владельцу риск вне скоупа этой фичи (см. `research.md` §6). |
| VIII. Спецификация-первый маршрут | PASS | `spec.md` → `plan.md` (этот файл) → `tasks.md` (следующий шаг); исходники только в `src/` (хук `guard-src`). |

**Отдельно (не принцип, но условие приёмки конституции — Дополнительные ограничения):** ~15
GUID-параметров выборки — все обработаны резолвером и разобраны с владельцем (`params.md`, обновлено
2026-07-23, T040 завершён): 20 закрыты однозначно (включая `ОсновнойМеталл`, `СостояниеПлана` —
резолвлен по номеру плана №4286019 — и 4, подтверждённых владельцем несмотря на неточное написание
имени); 3 (`@Свойство`, `@СвойствоДМ`, `@ВидУстан`) закрыты решением **изменить запрос** (данные не
выгружены в источник — блоки `#Коррект`/`#ФаактДатаПлан`/`#СОстСУ` скорректированы, см. `params.md`).
Открытых GUID-параметров не осталось; живой прогон (T042) подтвердил точное совпадение раздела
`plans` с источником.

**Gate status**: PASS — нет нарушений, требующих `Complexity Tracking`.

## Project Structure

### Documentation (this feature)

```text
specs/001-vygruzka-i-sverka-dannyh/
├── plan.md              # This file (/speckit-plan command output)
├── research.md          # Phase 0 output (/speckit-plan command)
├── params.md             # Phase 0 output — резолвинг ~15 GUID-параметров (/speckit-plan command)
├── data-model.md        # Phase 1 output (/speckit-plan command)
├── quickstart.md        # Phase 1 output (/speckit-plan command)
├── contracts/           # Phase 1 output (/speckit-plan command)
├── checklists/requirements.md  # Spec quality checklist (/speckit-specify command)
└── tasks.md             # Phase 2 output (/speckit-tasks command - NOT created by /speckit-plan)
```

### Source Code (repository root)

Single project (CLI/batch), по `docs/process/repository-standard.md` («backend-only», адаптировано под
ETL без API):

```text
src/
├── config/              # чтение периода/GUID-параметров (CLI+env), секретов (.env/CI)
├── db/                   # подключение к MSSQL (pyodbc), retry-обвязка (tenacity)
├── extract/              # запросы выгрузки: планы, заявки, справочники, остатки (.Итоги@3999)
├── reconcile/            # сверка выгрузки с источником + построение отчёта о расхождениях
└── cli.py                # точка входа (click) — команда запуска прогона

tests/
├── unit/                 # чистая логика (резолв КонтрагентСклад, допуск сверки и т.п.)
├── integration/          # против тестовой БД/выборки (testing-baseline.md)
└── contract/             # соответствие выходных данных data-model.md/contracts/
```

**Structure Decision**: single-project CLI, без `frontend`/`backend`-разделения (нет UI) и без
`api/`-контракта в смысле HTTP — «контракт» этой фичи это структура данных выгрузки и отчёта о сверке,
потребляемая этапом 2 (см. `contracts/`).

## Complexity Tracking

*Пусто — Constitution Check выше не выявил нарушений, требующих обоснования.*
