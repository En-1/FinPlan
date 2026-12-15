# Quickstart: проверка фичи 011 локально

## Юнит-проверка (без БД)

```powershell
.venv\Scripts\pytest.exe tests/unit/test_train_grains.py tests/unit/test_scheduled_capture.py -q
.venv\Scripts\pytest.exe -m "not data_dependent" -n auto --durations=20   # канон кода
```

## Прогон движка вживую (план-контур, read-only, БЕЗ публикации)

Требуются env BI-реплики (`MSSQL_*`), как у любого захвата; POST соседу не выполняется
(`CAPTURE_PUBLISH` не задан; `CI_PIPELINE_SOURCE` не schedule — публикация выключена по умолчанию).

1. Поезд последовательно (сравнение поведения):
   ```powershell
   $env:TRAIN_PARALLEL="0"; $env:TRAIN_GRAIN_TIMEOUT_MINUTES="90"
   .venv\Scripts\python.exe -m src.capture.scheduled run
   ```
2. Поезд параллельно:
   ```powershell
   $env:TRAIN_PARALLEL="1"
   .venv\Scripts\python.exe -m src.capture.scheduled run
   ```
3. Журналы зерён: `out/grain-logs/<grain>.log`; сводка поезда — в конце stdout.

## A/B «последовательный vs параллельный» (критерий 2)

Драйвер `tmp/ab161.py` (не коммитится): один бандл → движок в обоих режимах с разными
`FINPLAN_CAPTURE_DIR` → сравнение `rows.csv.gz` (байты) и `meta.json` (без `created_at`).
Условия и результат — в заморозку `docs/handoff/161-freeze.md`.

## Откат в прод

CI-переменная `TRAIN_PARALLEL=0` (переменные проекта → все запуски расписания/ручные) —
последовательная цепочка прежней семантики. Код возврата и таймаут — см.
`specs/011-parallel-train-grains/contracts/train-grain-orchestration.md`.
