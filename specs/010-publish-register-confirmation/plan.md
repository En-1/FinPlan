# Implementation Plan: Подтверждение публикации по регистру (M1б)

**Branch**: `010-publish-register-confirmation` | **Date**: 2026-12-10 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/010-publish-register-confirmation/spec.md`

## Summary

Первичная потребность: ворота подтверждения publish `balances` (~11 мин ожидания HTTP-ответа при
уже записанной версии) снимаются сменой источника подтверждения — регистром, а не ответом сервиса.
Технический подход (research D1–D5): POST отправляется с коротким read-timeout; при транспортном
сбое клиент опрашивает `GET /capture/batches` по (`as_of`, `grain`, `fingerprint`, `status=accepted`)
с периодом и бюджетом; при промахе бюджета — страховочный повтор POST по существующим правилам
tenacity с финалом «исход неизвестен» (код 19). Быстрый живой ответ — прежний путь без опроса.
Оба мира видимости версии (ранний flush против коммит-в-конце, ответ соседей 2026-12-10) закрыты
бюджетной арифметикой: механизм обязан быть не хуже прежнего поведения в каждом из них.

## Technical Context

**Language/Version**: Python 3.13.3 (`.venv/Scripts/python.exe`, пины `requirements-dev.txt`/`src/requirements.txt`)

**Primary Dependencies**: httpx (клиент сервиса), tenacity (повторы), pytest (тесты; голый pytest на станции не установлен)

**Storage**: N/A — своя сторона ничего не хранит; регистр `app_fin_plan_db.dbo.capture_batch` — соседский, читается через сервис

**Testing**: `.venv/Scripts/pytest.exe -m "not data_dependent"`; новые тесты — `tests/unit/test_publish_register_poll.py` + правки существующих фикстур; MCP read-only

**Target Platform**: станция Windows (pwsh, cp866) + CI GitLab; прод-прогон вне окна

**Project Type**: batch/ETL CLI (принцип VI: HTTP-клиент — да, HTTP-сервис — нет)

**Performance Goals**: ворота подтверждения balances ≤2 мин при ранней видимости версии; при поздней (коммит-в-конце) — не дольше прежних ~11 мин, но без слепых повторов POST

**Constraints**: секреты только env; `.mcp.json`/`Выборка.*` не трогать; сторож `watchdog` логически не меняется; соседский сервис не меняется

**Scale/Scope**: правка одного клиента (`src/capture/publisher.py`), настроек (`src/config/settings.py`), перенос трёх примитивов чтения `/batches` из `scheduled.py` в `publisher.py` (дедупликация), тесты

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Принцип | Оценка |
|---|---|
| I — числа == источник | Соответствует: подтверждение не меняет данные, только источник факта «версия записана»; никаких тихих преобразований — сверка по отпечатку, чужой отпечаток → конфликт, не успех |
| II — путь записи за сервисом | Соответствует: запись по-прежнему только POST через `fin-plan`; чтение — через его же читающий эндпоинт (контракт регистра §12.7); прямой SQL не вводится |
| III — идемпотентность/транзакционность | Соответствует: повтор POST сохранён страховкой; клиент по-прежнему передаёт ключ (as_of+grain) и отпечаток; новых путей записи нет |
| IV — границы владения | Соответствует: не пишем в `app_fin_plan_db` ни напрямую, ни мимо сервиса |
| V — сверка с источником | Частично: сверка здесь — подтверждение факта записи (регистр), не сверка чисел; построчная сверка остаётся вне окна (read_rows не трогаем) |
| VI — batch, не HTTP-сервис | Соответствует: только клиентские вызовы; опрос — клиентский цикл с бюджетом, не серверный эндпоинт |
| VII — секреты | Соответствует: новые env — не секреты; токен по-прежнему только в памяти процесса |
| VIII — SDD-маршрут | Соответствует: полный SDD, фича 010; гейты verify+review после заморозки |
| IX — единый момент | Соответствует: опрос матчит `as_of` точно (парсер устойчив к точности хранения); смешения срезов нет |
| X — проверка обязана падать | План обязателен: мутационное зондирование нового кода — задача T-зонд с критерием приёмки в tasks.md; симметрия — см. research D11 |

Нарушений нет. Complexity Tracking не заполняется.

## Project Structure

### Documentation (this feature)

```text
specs/010-publish-register-confirmation/
├── plan.md              # этот файл
├── research.md          # Phase 0: решения D1–D11
├── data-model.md        # Phase 1: сущности подтверждения
├── quickstart.md        # Phase 1: локальная проверка
├── contracts/
│   └── publish-confirmation.md  # Phase 1: контракт подтверждения и env
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
src/
├── capture/
│   ├── publisher.py     # M1б: _post_once, опрос регистра, PublishResult.confirmed_via,
│   │                    #      перенос _BATCHES_PATH/_BATCHES_PAGE/_extract_batches (единый источник)
│   └── scheduled.py     # импорт перенесённых примитивов у сторожа (логика не меняется)
├── config/
│   └── settings.py      # PublisherSettings: post_timeout/poll_interval/poll_budget + env
└── cli.py               # не меняется: publish() сигнатура и отчёт прежние

tests/unit/
├── test_publish_register_poll.py   # новые сценарии M1б
├── test_publish_idempotency.py     # существующие: регресс быстрого пути
└── test_scheduled_capture.py       # существующие: сторож после переноса примитивов
```

**Structure Decision**: единый существующий layout проекта (`src/`+`tests/`); новых модулей нет —
изменения сосредоточены в клиенте публикации, котором принадлежит вся механика сервиса.

## Complexity Tracking

> Не заполняется: нарушений конституции нет.
