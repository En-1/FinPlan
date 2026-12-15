# Implementation Plan: Параллельность зерён поезда (М3)

**Branch**: `main` | **Date**: 2026-12-15 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification из `/specs/011-parallel-train-grains/spec.md`; мандат окна 161;
research [research.md](research.md).

## Summary

После единого readiness (М2) поезд исполняет три зерна параллельно вместо последовательной цепочки:
полное время идёт от суммы путей к максимуму (критический путь — balances). Механика: один движок
исполнения зерён (`src/capture/train_grains.py`, `subprocess.Popen` + poll-цикл) с двумя политиками —
параллельная (умолчание, `TRAIN_PARALLEL` unset/`1`) и последовательная (`TRAIN_PARALLEL=0`, ранняя
семантика: упавшее зерно останавливает цепочку). Вывод каждого зерна — по-зёрнный журнал-файл
(`out/grain-logs/<grain>.log`), эхо в журнал поезда цельным блоком при завершении; финальная сводка
поезда. Падение зерна не валит остальные; итоговый код — «худшее из зерён» (первый упавший в
порядке поезда; 30 — только без падений). Таймаут зерна (`TRAIN_GRAIN_TIMEOUT_MINUTES`, дефолт 90,
код 34). Числа/отпечатки/строки зерён не меняются — A/B «последовательный vs параллельный»
байт-в-байт на одном бандле (R7). Решения с обоснованием — [research.md](research.md) R1–R9.

## Technical Context

**Language/Version**: Python 3.13 (venv станции; CI-образ python:3.13-slim)

**Primary Dependencies**: stdlib (`subprocess`, `time`, `pathlib`, `dataclasses`); существующие
`src.capture.scheduled`, `src.capture.readiness_bundle`, `src.capture.store`; pytest (юнит).

**Storage**: без новых хранилищ; файлы прогона — `out/grain-logs/<grain>.log` (новые),
`out/sync-journal.jsonl` (контракт не меняется), `out/captures/…` (не меняется).

**Testing**: `.venv/Scripts/pytest.exe -m "not data_dependent"` (канон кода, гейтит MR);
`-m "data_dependent"` — набор данных; A/B — драйвер `tmp/ab161.py` (план-контур, read-only,
publication off).

**Target Platform**: CI-раннер (Linux docker, bash) + станция Windows (pwsh, venv) — движок
платформно-нейтрален (`Popen`/`poll`/`kill` на обеих).

**Project Type**: batch/ETL (CLI-поезд по расписанию, принцип VI).

**Performance Goals**: полная загрузка поезда (старт джобы → запись третьего зерна по `loaded_at`)
≤ 35 мин в живом контроле; цель после М3 по лесенке §7 ~27–35 мин (расчёт по фактам, не обещание).

**Constraints**: POST соседу в окне запрещён (A/B без publish); секреты только env;
прод-прогоны окно не запускает; BI-реплика read-only; параллельная нагрузка трёх вычиток —
осознанный риск §11 (живой контроль после гейтов).

**Scale/Scope**: инкремент — 1 новый модуль (~300 строк), правка `scheduled.py` (вынос инлайн-блоков
зерён, −120 строк), тесты (~15 новых/адаптированных); канон 1215/1/0 → новое число одно.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Принцип | Проверка | Статус |
|---|---|---|
| I (числа == источник) | Числа/отпечатки/строки зерён не меняются: A/B байт-в-байт (R7, FR-012); SQL зерён не трогается | PASS по плану |
| II (записанное == расчёт) | Публикация не меняется (М1б), порядок публикаций произволен по контракту §4.4–§4.7 | PASS по плану |
| III (безопасность записи) | Параллельные POST идемпотентны (409 по отпечатку, UNIQUE(as_of, grain)); вставки — сторона сервиса | PASS по контракту |
| IV (явный контракт) | Журнал поезда и CLI зерён не меняются; новые env-флаги документированы (contracts/train-grain-orchestration.md) | PASS по плану |
| V (сверка) | Сверки не в предмете; A/B — контроль инварианта «режим не меняет данные» | PASS по плану |
| VI (batch, не HTTP) | Движок — процессы, никаких сервисов/демонов; healthz не вводится (backlog) | PASS |
| VII (секреты/MCP) | Секреты — env, как сегодня; MCP-конфиг не трогается | PASS |
| VIII (SDD + гейты) | Полный SDD (фича 011), гейты verify+review по мандату; мутационное зондирование — задача tasks | PASS по маршруту |
| IX (единый момент) | Один бандл — один `as_of`; отсечка `AdmInserted <= as_of` у зерён прежняя; второй срез не вводится | PASS (R7) |
| X (проверка обязана падать) | Зонды T-mut: параллельность, изоляция падения, правило худшего кода, таймаут, блочность эха — все обязаны краснеть | PASS по плану |

## Project Structure

### Documentation (this feature)

```text
specs/011-parallel-train-grains/
├── plan.md              # этот файл
├── research.md          # Phase 0: R1–R10
├── data-model.md        # Phase 1: сущности движка
├── quickstart.md        # Phase 1: как проверить фичу локально
├── contracts/
│   └── train-grain-orchestration.md  # Phase 1: env-флаги, коды, формат журналов
├── checklists/
│   └── requirements.md
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
src/capture/
├── scheduled.py         # run(): вынос шагов зерён в движок; ветка режимов; новые константы
└── train_grains.py      # НОВЫЙ: движок зерён поезда (Popen, poll, таймауты, эхо, сводка)

tests/unit/
├── test_scheduled_capture.py   # адаптация поездных фикстур под Popen; новые тесты режимов
└── test_train_grains.py        # НОВЫЙ: движок — параллельность, изоляция, худший код,
                                # таймаут, журналы-блоки, мутационные пины

tmp/ab161.py             # A/B-драйвер (не коммитится, tmp/)
```

## [2026-12-15] Закрытые решения плана (сводка; обоснования — research.md)

1. **Механизм**: Popen + poll-цикл в родителе; зерна остаются процессами (R2).
2. **Модуль**: `src/capture/train_grains.py`, один движок, две политики планирования (R1/R5).
3. **Вывод зерён**: по-зёрнные файлы `out/grain-logs/<grain>.log` (env `FINPLAN_GRAIN_LOG_DIR`),
   эхо блоком при завершении, сводка в конце (R3).
4. **Итоговый код**: первый упавший в порядке поезда; 30 — только без падений; 34 — таймаут (R4/R6).
5. **Режимы**: `TRAIN_PARALLEL` (умолчание 1); откат — CI-переменная `TRAIN_PARALLEL=0`;
   последовательная политика сохраняет раннюю семантику цепочки (R5).
6. **Таймаут**: `TRAIN_GRAIN_TIMEOUT_MINUTES`, дефолт 90, ≤0 — выключен; kill + журнал + код 34 (R6).
7. **A/B**: один бандл, один движок, оба режима, разные `FINPLAN_CAPTURE_DIR`; сравнение
   `rows.csv.gz` байты + `meta.json` без `created_at` (R7).
8. **Не меняется**: журнал-контракт, CLI, билдеры argv, М2/М1б, сторож, CI-конфиг, регистр (R8).

## Constitution Re-check (после Phase 1)

Дизайн data-model/contracts против принципов:IX — срез один (бандл), X — зонды запланированы
(T-mut, все симметричные/асимметричные классы названы), VI — процессная оречестрация, III —
параллельные вставки только через идемпотентный POST сервиса (наша сторона не пишет в БД проекта
напрямую). PASS.

## Deliverables

1. `src/capture/train_grains.py` — движок (спецификация интерфейса — data-model.md).
2. `src/capture/scheduled.py` — интеграция: ветка режимов, вынос блоков, константы кодов.
3. `tests/unit/test_train_grains.py` + адаптация `tests/unit/test_scheduled_capture.py`.
4. `specs/011-parallel-train-grains/{data-model,quickstart}.md`, `contracts/train-grain-orchestration.md`.
5. A/B-отчёт (tmp-артефакты) — числа в заморозку; мутационное зондирование — отчёт в tasks/заморозку.
