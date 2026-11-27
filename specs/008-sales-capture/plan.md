# Implementation Plan: Выгрузка факта продаж в базу захвата (008)

**Branch**: `main` (форк, модель двух контуров) | **Date**: 2026-11-27 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/008-sales-capture/spec.md`; research — [research.md](research.md);
data-model — [data-model.md](data-model.md); контракт-расширение — [contracts/sales-grain-extension.md](contracts/sales-grain-extension.md).

## Summary

Ежедневный слепок **факта продаж** (новый grain `sales` захвата) по запросу 1С владельца
(`out/Запрос1с_Продажи.txt`, 4 ветки UNION ALL по `РегистрыНакопления.Продажи`, зерно с бакетом
месяца): T-SQL против BI-реплики → строки → `POST /capture/load` → `capture_row`. Период —
полуоткрытый интервал `[1-е прошлого, 1-е следующего)` от дня прогона (динамика, не свойство
версии; `as_of` — отдельно по правилу 12). Полиморфные регистраторы ветки 1 — параллельными LEFT
JOIN шапок (Реализация/Возврат/КорректировкаРеализации; приём `#kzh_real`, окна 149/154). Встраивается
в существующие точки расширения механики 2.5 (Phase 0: дублирования нет — research §5; актуальная
карта — разведка explorer 27.11: образец — `balances_grain.py`, `_GRAIN_SOURCES`, отдельные
кортежи источников/полей). Контракт `capture-register-v1` расширяется аддитивно (§4.7). ТЗ соседям
на приём нового grain (прецедент ЗаяФакт/151) — до публикации; тест-публикация — после их деплоя.
Поезд CI — шагом после balances-захвата.

## Technical Context

**Language/Version**: Python 3.11+ (pyproject), pyodbc, SQL Server (BI-реплика `bigsoft5_bi_storage`).

**Primary Dependencies**: существующий стек захвата (`src/capture/*`, `src/extract/*`,
`src/db/connection.py`, `src/config/resolved_params.py`, `src/config/source_registry.py`); сервис
`fin-plan` (`POST /auth/login`, `POST /capture/load`) — без изменений с нашей стороны; приём нового
grain — ТЗ соседям (research §5в).

**Storage**: регистр `app_fin_plan_db` через сервис (записи у задания нет); локальный архив
`store.py` (rows.csv.gz + meta.json).

**Testing**: pytest; канон `.venv/Scripts/pytest.exe -m "not data_dependent" -n auto`; эталон входа
— число базы входа окна реализации (замер, одна команда — одно число; база 154: 1098/0/1 + 52);
моки `fetch_all` в модуле-владельце; мутационное зондирование — задача реализации (конституция X).

**Target Platform**: тот же batch-контур/поезд CI (run-batch), Windows-хост проекта.

**Project Type**: batch/ETL-модуль существующего конвейера.

**Performance Goals**: захват 4 веток за 2-месячное окно (~246 тыс. строк регистра, замер 26.11;
grain после свёртки меньше) в бюджет поезда после balances-шага; тело CSV.gz — замер первого
прогона (прецедент balances: 376 665 строк, захват `20261117T061454`).

**Constraints**: только `src/` для исходников; правки контракта — аддитивные; входные артефакты
(`Выборка.sel/sql`, `out/Запрос1с_Продажи.txt`, `.mcp.json`) не трогать; прод-прогон и
тест-публикация — не нами (последняя — после деплоя соседей); loader/КалькуляторОПТ — соседний
контур, фича их не трогает.

**Scale/Scope**: 246 256 строк регистра за окно (замер 26.11: 1_опт 200 314 · Е-ком 10 824 ·
Розница 34 661 · интернет 457); слепок несёт 2 месяца данных (закрытый прошлый + растущий текущий).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Принцип | Статус | Основание |
|---|---|---|
| I. Не выдумывать данные | ✅ | 3 GUID — счёт-сверка 26.11 (контроль живым прогоном против эталона); `Количество = вес` — замер 491 356/491 357; NULL ≠ 0 (`null_rub_rows`); ветка 4 = ref группы, не выдуманный ключ |
| III. Воспроизводимость входов | ✅ | слепок версиями, отпечаток, идемпотентность (`as_of`, `sales`); период выгрузки — функция дня прогона, зафиксированная в метаданных версии |
| V. Наблюдаемость неполноты | ✅ | счётчики `null_rub_rows`, нераспознанных видов регистраторов, сентинелов, AdmDeleted; свежесть источников в паспорте |
| VI. HTTP-клиент — можно | ✅ | публикация через сервис, записи в БД нет |
| IX. Единый момент | ✅ | `as_of = MAX(vintage)` не-откатываемых (правило 12), разрывы печатаются; окно периода — свойство прогона, не `as_of` |
| X. Мутации/симметрия | ✅ | мутационное зондирование — задача реализации со своим критерием приёмки; INV-S симметричны INV-B |
| Риск | ✅/внимание | новый grain в `app_fin_plan_db` через сервис — высокий риск: полный SDD (этот маршрут), гейты verify+review (расчёт/числа), метка [Δ] |

Нарушений нет; Complexity Tracking не заполняется.

## Project Structure

### Documentation (this feature)

```text
specs/008-sales-capture/
├── spec.md                          # спецификация (/speckit-specify, clarify 26–27.11)
├── checklists/requirements.md       # чек-лист качества спеки
├── plan.md                          # этот файл
├── research.md                      # Phase 0: перевод веток, зерно, источники, переиспользование
├── data-model.md                    # Phase 1: grain sales, источник, INV-S, ФЗ-контроль
├── contracts/sales-grain-extension.md  # аддитивное расширение capture-register-v1 (§4.7)
├── quickstart.md                    # команды прогона/тестов/сверки
└── tasks.md                         # /speckit-tasks
```

### Source Code (repository root)

```text
src/
├── extract/
│   └── sources/
│       └── sales_src.py             # НОВЫЙ: T-SQL 4 веток, полиморфные джойны, гигиена, счётчики
├── capture/
│   ├── model.py                     # +Literal 'sales'; SALES_SOURCES; поля contractor_ref/dept_group;
│   │                                #  sales_key; диспетчер key()
│   ├── sales_grain.py               # НОВЫЙ: to_capture_row_sales / fold_sales (образец balances_grain.py)
│   ├── validate.py                  # +_SALES_REF_FIELDS, INV-S1..S4, ветка check_rows
│   ├── fingerprint.py               # +SALES_FIELDS (отдельный кортеж), fields_for, wire_value
│   ├── publisher.py                 # columns_for('sales') по fields_for
│   ├── service.py                   # +_SOURCE_TABLES (блок sales), _GRAIN_SOURCES, build_sales_capture
│   ├── retention.py                 # +DEFAULT_LIMITS['sales']
│   └── scheduled.py                 # +шаг поезда после balances (env-флаг, журнал, exit-код 3x)
├── config/
│   ├── resolved_params.py           # +CONTRACT_TYPE_WITH_BUYER, SALES_DEPT_PROP, INTERNET_BUYERS_GROUP
│   │                                #  (трасса: счёт-сверка 26.11, конфигурация «Торговля» 10.3.9.14)
│   └── source_registry.py           # Продажи: блок ("bal",)→("bal","sales"); +ДР-таблица реализаций;
│   │                                #  +dimensions (Подразделения/Договоры/Группы/Организации/Валюты)
└── cli.py                           # capture --grain sales (Choice) или отдельная команда (образец
                                    #  capture-balances :1039)
tests/
├── unit/                            # INV-S, счётчики, sales_grain, fingerprint/publisher, scheduled-шаг
└── integration/ (data_dependent)    # ФЗ-контроль аналитгруппы, живая BI
docs/
├── contracts/capture-register-v1.md # аддитивная правка §4.7 по contracts/sales-grain-extension.md
├── data-freshness.md                # +таблицы домена sales в перечень каденций
├── issues/sales-capture-spec-for-finplan.md  # НОВЫЙ: ТЗ соседям (до публикации)
└── (реестр допущений — по канону проекта)
```

**Structure Decision**: один проект, расширение существующих модулей захвата; новые файлы —
`sales_src.py`, `sales_grain.py` и артефакты фичи. Свёртка — отдельным модулем `sales_grain.py`
по фактическому прецеденту `balances_grain.py` (не внутри `grains.py`, разведка 27.11). Отдельных
параллельных реализаций не заводится (research §5).

## План реализации (этапы для tasks.md)

1. **Источник**: `sales_src.py` — перевод 4 веток дословно (research §1: фильтры/ВЫБОР-ы/группировки;
   полиморфные джойны ветки 1), параметры 3 GUID, полуоткрытый интервал, гигиена AdmDeleted +
   счётчики, нераспознанные виды регистраторов — счётчик.
2. **Grain**: `model.py`/`sales_grain.py`/`fingerprint.py`/`publisher.py`/`validate.py` — grain
   `sales`, поля, ключ, INV-S1..S4 (data-model §1, §4).
3. **Сервис-слой**: `service.py` (`_SOURCE_TABLES`, `_GRAIN_SOURCES`, `build_sales_capture`,
   паспорт), `cli.py`, локальный store.
4. **Свежесть**: `source_registry.py` (блок `sales` у Продажи, новая запись ДР, dimensions),
   `data-freshness.md`; `as_of` по правилу 12 (механика не меняется).
5. **Поезд**: шаг после balances-захвата (env-флаг, журнал, код возврата), стенд-прогон.
6. **Ретенция**: правило `sales` от замера первого тела.
7. **Контракт**: аддитивная правка `capture-register-v1.md` (§4.7, §3, §5, §9) по
   `contracts/sales-grain-extension.md`.
8. **ТЗ соседям**: `docs/issues/sales-capture-spec-for-finplan.md` — до публикации; тест-публикация
   после их деплоя (тройная сверка §19).
9. **Сверка**: rowdiff-sales против эталона оператора (тот же запрос), классы 104/134, планка
   ≥ 99,8 %; GUID-страховка — тем же прогоном.
10. **Реестр допущений** + приёмочные пункты (канон зелёный, рост назван, мутации).

## Complexity Tracking

Нет нарушений конституции — не заполняется.
