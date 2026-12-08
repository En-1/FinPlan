# Implementation Plan: Единый readiness на поезд (М2)

**Branch**: `main` (форк) | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)

**Input**: спецификация фичи `specs/009-unified-train-readiness/spec.md`; мандат окна 158.

## Summary

Поезд (`src/capture/scheduled.py:run`) вычисляет вердикт readiness один раз после прихода батча
(тем же `check_readiness`, что сегодня зовёт каждое зерно) и передаёт его зернам файлом-бандлом;
CLI-команды зерён принимают готовый вердикт по явному флагу `--readiness <path>` и пропускают
собственные пробы/скан. `recorded_at` записей журнала становится фактическим моментом завершения
каждого шага. Правила readiness и пороги не меняются — только кратность 3→1.

## Technical Context

**Language/Version**: Python 3.13 (станция 3.13.3, CI python:3.13-slim)

**Primary Dependencies**: pyodbc (BI-реплика, read-only), click (CLI), pytest (тесты); новых
зависимостей нет.

**Storage**: файл-бандл `out/readiness-bundle.json` (JSON, внутренний артефакт поезда); журнал
`out/sync-journal.jsonl` (как сегодня).

**Testing**: `.venv\Scripts\pytest.exe -m "not data_dependent"` (канон числа — в tasks.md и
заморозке); data-dependent прогоны A/B — вручную, план-контур, publication off.

**Target Platform**: Windows-станция (dev), Linux CI (docker); код платформо-нейтрален.

**Project Type**: batch/ETL CLI.

**Performance Goals**: readiness-фаза поезда ≈ одна readiness (~6 мин против ~18 мин суммарно);
критерий SC-001.

**Constraints**: BI-реплика read-only; срез фиксирован одним `as_of`; правила readiness неизменны.

**Scale/Scope**: `src/capture/scheduled.py`, `src/cli.py`, `src/capture/service.py`,
новый `src/capture/readiness_bundle.py`, рефактор `src/capture/store.py` (извлечение сериализации
вердикта), тесты.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Принцип | Оценка | Комментарий |
|---|---|---|
| I (тихие преобразования запрещены) | PASS | Бандл не преобразует данные; битый бандл = явный отказ (FR-007), не fallback |
| III (ответ на входах) | PASS | Вердикт, as_of и водяные знаки доезжают до паспорта версии как сегодня |
| V (неполнота не скрывается) | PASS | Факты проверок (пробы, `decided_at`, своевременность) переносятся в бандл целиком; «не проводилась» ≠ «прошла» сохраняется формой вердикта |
| VI (batch, не сервис) | PASS | Поезд — процесс; бандл — файл между процессами одного прогона |
| IX (согласованный срез) | УСИЛЕНО | Один `as_of` на поезд — прямое следствие принципа; зерна 2/3 не перепроверяют (решение владельца) |
| X (проверка обязана падать; симметрия мутаций) | ПЛАН | Логика приёма бандла существует в 3 копиях (три CLI-команды) → обязательны симметричные мутации по всем трём; ветвление «бандл или пробы» — одна копия (`resolve_readiness`), мутации в неё — асимметричные, ловятся один раз |

## Project Structure

```text
src/
├── capture/
│   ├── scheduled.py          # поезд: единый readiness, бандл, recorded_at по шагам, статус readiness_failed
│   ├── service.py            # resolve_readiness (одна копия ветвления «бандл или пробы»)
│   ├── readiness_bundle.py   # НОВЫЙ: сериализация вердикта+решения, save/load бандла
│   └── store.py              # рефактор: JSON вердикта — через readiness_bundle (та же форма)
└── cli.py                    # --readiness в _capture_options (три команды), вызов resolve_readiness

tests/
├── unit/
│   ├── test_readiness_bundle.py      # НОВЫЙ: round-trip, симметрия с meta.json, отказы
│   ├── test_scheduled_capture.py     # правка: единый readiness, бандл в argv, recorded_at, readiness_failed
│   └── test_cli_readiness_wiring.py  # НОВЫЙ: проводка флага в трёх командах, симметричные мутации
└── contract/
    └── test_capture_meta.py          # защита: форма JSON вердикта в meta.json не изменилась
```

**Structure Decision**: без новых каталогов; точка расширения — новый модуль сериализации, остальное
— правки по существующим адресам.

## Milestones (детализация — tasks.md)

1. Сериализация: `readiness_bundle.py` + рефактор `store.py` (форма meta.json неизменна — контракт-тесты).
2. Приём в CLI: `--readiness` в `_capture_options`, `resolve_readiness` в `service.py`, FR-008 период-гейт.
3. Поезд: единый readiness, бандл-файл, argv с `--readiness`, `recorded_at` по шагам, статус
   `readiness_failed`, обработка отказов.
4. Тесты: новые + правка существующих; мутационное зондирование (симметричные мутации ×3).
5. Прогоны: канон юнит-набора; A/B на живой BI (publication off); замер readiness-фазы.

## Complexity Tracking

Нарушений конституции нет — таблица не заполняется.
