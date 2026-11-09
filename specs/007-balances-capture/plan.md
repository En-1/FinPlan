# Implementation Plan: Выгрузка товарных остатков в базу захвата (007)

**Branch**: `main` (форк, модель двух контуров) | **Date**: 2026-11-09 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/007-balances-capture/spec.md`; research — [research.md](research.md);
data-model — [data-model.md](data-model.md); контракт-расширение — [contracts/balances-grain-extension.md](contracts/balances-grain-extension.md).

## Summary

Ежедневный слепок **товарных остатков** (новый grain `balances` захвата) по единому 1С-запросу
(товарные секции, уровень таб2): T-SQL против BI-реплики → строки → `POST /capture/load` →
`capture_row`. Зерно: `as_of × серия × номенклатура × Склад × СкладОст × ТипСклад × ТипСкладОст ×
Поле1`; меры шт и масса (`Вес серии × шт`). Встраивается в существующие точки расширения механики
2.5 (Phase 0: дублирования нет — research §5); контракт `capture-register-v1` расширяется
аддитивно. ЗЗ-выходы не выгружаются (уже в слепке B6/B9). Поезд CI — шагом после основного слепка.

## Technical Context

**Language/Version**: Python 3.11+ (pyproject), pyodbc, SQL Server (BI-реплика `bigsoft5_bi_storage`).

**Primary Dependencies**: существующий стек захвата (`src/capture/*`, `src/extract/*`,
`src/db/connection.py`, `src/config/resolved_params.py`); сервис `fin-plan`
(`POST /auth/login`, `POST /capture/load`) — без изменений.

**Storage**: регистр `app_fin_plan_db` через сервис (записи у задания нет); локальный архив
`store.py` (rows.csv.gz + meta.json).

**Testing**: pytest; канон `.venv/Scripts/pytest.exe -m "not data_dependent" -n auto`; эталон входа
981/0/1 + 49 deselected; моки `fetch_all` в модуле-владельце guard'а.

**Target Platform**: тот же batch-контур/поезд CI (run-batch), Windows-хост проекта.

**Project Type**: batch/ETL-модуль существующего конвейера.

**Performance Goals**: захват ~430 тыс. строк (верхняя оценка) в бюджет поезда после основного
слепка; тело CSV.gz — замер первого прогона (прецедент: 143 977 строк ≈ 2,39 МиБ / 77 с).

**Constraints**: только `src/` для исходников; правки контракта — аддитивные; входные артефакты
(`Выборка.sel/sql`, `.mcp.json`) не трогать; прод-прогон — не нами.

**Scale/Scope**: 430 285 строк / 387 107 серий / 15 720 номенклатур / 17,0 млн шт (замер 09.11,
верхняя оценка без фильтра типа номенклатуры).

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Принцип | Статус | Основание |
|---|---|---|
| I. Не выдумывать данные | ✅ | параметры — резолв/T040 (`&ДЖерум` — TODO-запрос), `mass_fine` не объявлена, NULL-семантика зафиксирована |
| III. Воспроизводимость входов | ✅ | слепок версиями, отпечаток, идемпотентность (`as_of`, `balances`) |
| V. Наблюдаемость неполноты | ✅ | счётчики AdmDeleted/zero-mass/сентинелов, свежесть источников в паспорте |
| VI. HTTP-клиент — можно | ✅ | публикация через сервис, записи в БД нет |
| IX. Единый момент | ✅ | `as_of = MAX(vintage)` не-откатываемых (правило 12), разрывы печатаются |
| X. Мутации/симметрия | ✅ | мутационное зондирование — задача реализации со своим критерием приёмки |
| Риск | ✅/внимание | запись в `app_fin_plan_db` — высокий риск: полный SDD (этот маршрут), гейты по предмету назначит планировщик |

Нарушений нет; Complexity Tracking не заполняется.

## Project Structure

### Documentation (this feature)

```text
specs/007-balances-capture/
├── spec.md                          # спецификация (/speckit-specify)
├── checklists/requirements.md       # чек-лист качества спеки
├── plan.md                          # этот файл
├── research.md                      # Phase 0: секции/параметры/свежесть/переиспользование
├── data-model.md                    # Phase 1: grain balances, источник, INV, ФЗ-тест
├── contracts/balances-grain-extension.md  # аддитивное расширение capture-register-v1
├── quickstart.md                    # команды прогона/тестов/сверки
└── tasks.md                         # /speckit-tasks
```

### Source Code (repository root)

```text
src/
├── extract/
│   └── sources/
│       └── goods_balances_src.py    # НОВЫЙ: T-SQL товарных секций, fetch, гигиена, масса
├── capture/
│   ├── model.py                     # +Literal 'balances', +поля, +balances_key, +CAPTURE_SOURCES
│   ├── grains.py                    # +ветка balances: to_capture_row / fold / ключ
│   ├── validate.py                  # +INV-B1..B4, ветка по grain
│   ├── fingerprint.py               # +поля в _FIELDS (хвост)
│   ├── publisher.py                 # +columns_for('balances')
│   ├── service.py                   # +_SOURCE_TABLES, паспорт нового источника
│   ├── retention.py                 # +правило balances
│   └── scheduled.py                 # +шаг поезда после основного слепка (env-флаг, журнал, сигнал)
├── config/
│   ├── resolved_params.py           # +&ДЖерум (после T040-резолва)
│   └── source_registry.py           # +классы каденций новых таблиц
└── cli.py                           # capture --grain balances (гейты, publish)
tests/
├── unit/                            # INV-B, счётчики, grains-balances, scheduled-шаг, publisher
└── integration/                     # data_dependent: ФЗ-тест, живая BI
docs/
├── contracts/capture-register-v1.md # аддитивная правка по contracts/balances-grain-extension.md
├── data-freshness.md                # +таблицы нового домена в перечень каденций
└── (реестр допущений — по канону проекта)
```

**Structure Decision**: один проект, расширение существующих модулей захвата; новые файлы —
`goods_balances_src.py` и артефакты фичи. Отдельные параллельные реализации не заводятся (research §5).

## План реализации (этапы для tasks.md)

1. **Источник**: `goods_balances_src.py` — перевод товарных секций (research §1: без ЗЗ и его
   ветвей), параметры (8), AdmDeleted-гигиена + счётчики, масса, вырез таб2. ФЗ-тест (data_dependent).
2. **Grain**: `model.py`/`grains.py`/`fingerprint.py`/`publisher.py`/`validate.py` — grain
   `balances`, поля, ключ, INV-B1..B4 (data-model §1, §4).
3. **Сервис-слой**: `service.py` (`_SOURCE_TABLES`, сборка CaptureMeta/паспорта), `cli.py`
   (`--grain balances`), локальный store.
4. **Свежесть**: `source_registry.py` классы, data-freshness.md перечень; as_of по правилу 12.
5. **Поезд**: шаг после основного слепка, env-флаг, журнал, коды возврата; стенд-прогон расписания.
6. **Ретенция**: правило `balances` от замера первого тела.
7. **Контракт**: аддитивная правка `capture-register-v1.md` по `contracts/balances-grain-extension.md`.
8. **Сверка**: rowdiff товарных блоков, классы 104/134 + «объединение», планка ≥ 99,8 %.
9. **Реестр допущений** + приёмочные пункты ТЗ (канон зелёный, рост назван).

## Complexity Tracking

Нет нарушений конституции — не заполняется.
